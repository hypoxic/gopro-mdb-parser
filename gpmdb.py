#!/usr/bin/env python3
"""
GoPro Media Database (mdb*.db) Parser

Parses the GoPro media database format used by HERO cameras to index
and track media files on the SD card. The database uses McObject's
eXtremeDB embedded database engine.

Architecture:
- BufferReader: Utility class for reading binary data
- DictionaryParser: Parses database schema/dictionary
- BTreeTraverser: Traverses B-tree indexes to find records
- RecordParser: Schema-driven record parsing
- GoproMDBParser: Main interface
"""

import struct
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any, Set, Tuple
from pathlib import Path
from enum import IntEnum
import json


# =============================================================================
# Buffer Reader Utility
# =============================================================================

class BufferReader:
    """Utility class for reading binary data from a buffer.

    Provides consistent interface for reading various data types
    with bounds checking and optional base offset.
    """

    def __init__(self, data: bytes, base_offset: int = 0):
        self.data = data
        self.base_offset = base_offset

    def _abs_offset(self, offset: int) -> int:
        """Convert relative offset to absolute."""
        return self.base_offset + offset

    def read_u8(self, offset: int) -> int:
        """Read unsigned 8-bit integer."""
        off = self._abs_offset(offset)
        return self.data[off] if off < len(self.data) else 0

    def read_u16(self, offset: int) -> int:
        """Read unsigned 16-bit integer (little-endian)."""
        off = self._abs_offset(offset)
        if off + 2 <= len(self.data):
            return struct.unpack_from('<H', self.data, off)[0]
        return 0

    def read_u32(self, offset: int) -> int:
        """Read unsigned 32-bit integer (little-endian)."""
        off = self._abs_offset(offset)
        if off + 4 <= len(self.data):
            return struct.unpack_from('<I', self.data, off)[0]
        return 0

    def read_u64(self, offset: int) -> int:
        """Read unsigned 64-bit integer (little-endian)."""
        off = self._abs_offset(offset)
        if off + 8 <= len(self.data):
            return struct.unpack_from('<Q', self.data, off)[0]
        return 0

    def read_i32(self, offset: int) -> int:
        """Read signed 32-bit integer (little-endian)."""
        off = self._abs_offset(offset)
        if off + 4 <= len(self.data):
            return struct.unpack_from('<i', self.data, off)[0]
        return 0

    def read_f32(self, offset: int) -> float:
        """Read 32-bit float (little-endian)."""
        off = self._abs_offset(offset)
        if off + 4 <= len(self.data):
            return struct.unpack_from('<f', self.data, off)[0]
        return 0.0

    def read_bytes(self, offset: int, length: int) -> bytes:
        """Read raw bytes."""
        off = self._abs_offset(offset)
        end = min(off + length, len(self.data))
        return self.data[off:end] if off < len(self.data) else b''

    def read_cstring(self, offset: int, max_len: int = 64) -> str:
        """Read null-terminated string."""
        off = self._abs_offset(offset)
        if off >= len(self.data):
            return ""
        end = off
        while end < len(self.data) and end < off + max_len and self.data[end] != 0:
            end += 1
        try:
            return self.data[off:end].decode('utf-8', errors='replace')
        except:
            return ""

    def read_string_segments(self, offset: int, max_len: int, min_segment_len: int = 1) -> str:
        """Read string with multiple segments (handles GoPro's split format).

        GoPro sometimes stores strings like "HERO11 [garbage] Black" where
        there's non-printable data between segments.
        """
        off = self._abs_offset(offset)
        if off + max_len > len(self.data):
            max_len = len(self.data) - off
        if max_len <= 0:
            return ""

        raw = self.data[off:off + max_len]
        segments = []
        current = []
        for b in raw:
            if 32 <= b < 127:  # printable ASCII
                current.append(chr(b))
            else:
                if current:
                    seg = ''.join(current).strip()
                    if len(seg) >= min_segment_len:
                        segments.append(seg)
                    current = []
        if current:
            seg = ''.join(current).strip()
            if len(seg) >= min_segment_len:
                segments.append(seg)

        return ' '.join(s for s in segments if s)


# =============================================================================
# Data Structures
# =============================================================================

@dataclass
class DateField:
    """Date field - 4 bytes. Year is offset from 1980 (FAT filesystem style)."""
    year: int = 0         # u16 - offset from 1980
    month: int = 0        # u8
    day: int = 0          # u8

    @property
    def actual_year(self) -> int:
        return self.year + 1980 if self.year > 0 else 0


@dataclass
class TimeField:
    """Time field - 3 bytes."""
    minute: int = 0       # u8
    hour: int = 0         # u8
    second: int = 0       # u8


@dataclass
class DateTime:
    """DateTime composite - 7 bytes."""
    dt: DateField = field(default_factory=DateField)
    tm: TimeField = field(default_factory=TimeField)


@dataclass
class MCOVersion:
    """McObject eXtremeDB engine version."""
    major: int = 0
    minor: int = 0
    build: int = 0

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.build}"


@dataclass
class DbVersion:
    """Database schema version."""
    major: int = 0
    minor: int = 0


# =============================================================================
# Page Structures
# =============================================================================

class PageKind(IntEnum):
    """MCO page types."""
    DATA = 0           # Object/record data pages
    EXTENSION = 1      # Overflow for large records
    BTREE_LEAF = 2     # B-tree leaf nodes
    BTREE_NODE = 3     # B-tree internal nodes
    AUTOID_HASH = 4    # Auto OID hash bucket (MCO 7.x+)
    AUTOID_OVF = 5     # Auto OID overflow
    BLOB_HEAD = 6      # BLOB header
    BLOB_CONT = 7      # BLOB continuation
    INDEX_DIR = 8      # Index directory (MCO 7.x+)
    HASH_OVF = 9       # Hash overflow
    TRANS = 10         # Transaction pages
    FREELIST = 11      # Free page list
    FIXREC = 12        # Fixed record pages (dictionary)
    UNKNOWN_13 = 13    # Unknown/garbage
    STRING_EXT = 14    # String table extension
    TEMP = 15          # Temporary pages


@dataclass
class PageHeader:
    """Page header - 8 bytes."""
    kind: int = 0          # Lower 4 bits = PageKind
    flags: int = 0         # Upper 4 bits of kind byte
    extraflags: int = 0    # Additional flags
    user: int = 0          # User data (varies by page type)

    @property
    def page_kind(self) -> PageKind:
        try:
            return PageKind(self.kind & 0x0F)
        except ValueError:
            return PageKind.DATA


# =============================================================================
# Schema/Dictionary Structures
# =============================================================================

@dataclass
class FieldDef:
    """Field definition from dictionary."""
    name: str = ""
    field_type: int = 0    # FieldType enum value
    u_offset: int = 0      # Unpacked offset in struct
    u_size: int = 0        # Unpacked size
    array_size: int = 0    # 0 for scalar, >0 for array
    is_optional: bool = False


@dataclass
class TableDef:
    """Table/class definition from dictionary."""
    name: str = ""
    table_id: int = 0
    record_size: int = 0   # u_size of the struct
    fields: List[FieldDef] = field(default_factory=list)


@dataclass
class IndexDef:
    """Index definition from dictionary."""
    name: str = ""
    table_name: str = ""
    field_name: str = ""
    root_page: int = 0     # Page number of B-tree root


# =============================================================================
# Record Structures
# =============================================================================

@dataclass
class MdbSingleEx:
    """mdb_single_ex record - extended file metadata."""
    # Core fields (all cameras)
    file_handle: int = 0
    file_type_ex: int = 0
    duration: int = 0          # milliseconds
    size: int = 0              # bytes
    ctm: DateTime = field(default_factory=DateTime)   # creation time
    latm: DateTime = field(default_factory=DateTime)  # last access time

    # Extended fields (Hero8+)
    camera_model: str = ""
    sub_model: str = ""
    dir_no: int = 0
    grp_no: int = 0
    width: int = 0
    height: int = 0

    # Codec info
    avc_profile: int = 0
    avc_level: int = 0
    has_eis: int = 0

    # Additional metadata
    tag_cnt: int = 0
    chp_cnt: int = 0
    projection: int = 0
    lens_config: int = 0
    fov: int = 0
    has_hdr: int = 0


@dataclass
class MdbGroupedEx:
    """mdb_grouped_ex record - video group/chapter info.

    GUMI/GUSI Identifiers:
    - GUMI (Globally Unique Media ID): Uniquely identifies a media file.
      Present in all cameras since Hero5. Extract from MP4 via GPMF "GUMI" tag.
    - GUSI (GoPro Unique Segment Identifier): Uniquely identifies a segment.
      Hero11+ only. Second 8 bytes appear to be camera-specific fingerprint.
    """
    file_handle: int = 0
    frame_rate_timescale: int = 0
    frame_rate_duration: int = 0
    n_elems: int = 0
    grp_no: int = 0
    grp_ctm: DateTime = field(default_factory=DateTime)
    width: int = 0
    height: int = 0
    f_is_progressive: int = 0
    f_is_subsample: int = 0
    gusi: str = ""             # 16 bytes as hex
    gumi: str = ""             # 16 bytes as hex


# =============================================================================
# File Type Constants
# =============================================================================

FILE_TYPES = {
    0x0000: "None",
    0x1000: "Video",
    0x1003: "Video 3D Right",
    0x1005: "Video 3D Left",
    0x1010: "Video LRV",
    0x1020: "Video THM",
    0x1040: "Video TRV",
    0x1080: "Video WAV",
    0x1100: "Video Loop",
    0x1110: "Video Loop LRV",
    0x1180: "Video WAV Loop",
    0x1200: "Video Chaptered",
    0x1210: "Video Chaptered LRV",
    0x1280: "Video Chaptered WAV",
    0x11000: "Video Timelapse",
    0x2000: "Photo",
    0x2003: "Photo 3D Right",
    0x2005: "Photo 3D Left",
    0x2010: "Photo DNG",
    0x2100: "Photo Burst",
    0x2103: "Photo Burst 3D Right",
    0x2105: "Photo Burst 3D Left",
    0x2400: "Photo PIV",
    0x12100: "Photo Timelapse",
    0x22100: "Photo Continuous",
    0x42100: "Photo Nightlapse",
    0x102000: "Photo Night",
    0x4000: "Metadata",
    0x8000: "Audio",
    0x20001000: "Video 360",
}


# =============================================================================
# File Handle Decoder
# =============================================================================

def decode_file_handle(fh: int, is_360: bool = False) -> dict:
    """Decode a GoPro file handle into its components.

    File handle structure (8 bytes):
    - Byte 7 (bits 56-63): Type/flags
    - Byte 4 (bits 32-39): Directory number (100-999)
    - Bits 14-15: Chapter number - 1 (0=ch01, 1=ch02, 2=ch03, 3=ch04)
    - Bits 0-13: Base file number (0-16383)

    GoPro creates chapter files when recording exceeds ~4GB:
    - GX010001.MP4 (chapter 01)
    - GX020001.MP4 (chapter 02, same base file number)
    """
    dir_no = (fh >> 32) & 0xFF
    raw_file_no = fh & 0xFFFF
    type_flag = (fh >> 56) & 0xFF

    chapter = ((raw_file_no >> 14) & 0x3) + 1
    file_no = raw_file_no & 0x3FFF

    if is_360:
        prefix, extension = "GS", "360"
    else:
        prefix, extension = "GX", "MP4"

    filename = f"{prefix}{chapter:02d}{file_no:04d}.{extension}"

    return {
        'directory': f"{dir_no:03d}GOPRO",
        'file_number': file_no,
        'chapter': chapter,
        'type_flag': type_flag,
        'filename': filename,
        'estimated_path': f"{dir_no:03d}GOPRO/{filename}"
    }


# =============================================================================
# Dictionary Parser
# =============================================================================

class DictionaryParser:
    """Parse MCO dictionary/schema from database.

    The dictionary contains table definitions, field layouts, and index metadata.
    Location varies by MCO version:
    - MCO 5.x (Hero5-7): offset 0x0600
    - MCO 7.x (Hero8+): offset 0x0C00
    """

    # Known table names and their IDs
    TABLE_IDS = {
        'mdb_global': 1,
        'mdb_single': 2,
        'mdb_single_ex': 3,
        'mdb_grouped_ex': 4,
    }

    def __init__(self, data: bytes):
        self.data = data
        self.reader = BufferReader(data)
        self.mco_version = MCOVersion()
        self.dict_offset = 0
        self.tables: Dict[str, TableDef] = {}
        self.indexes: List[IndexDef] = []

    def parse(self) -> bool:
        """Parse dictionary and extract schema information."""
        # Find dictionary location by searching for MCO version pattern
        self.dict_offset = self._find_dictionary()
        if self.dict_offset == 0:
            return False

        # Parse MCO version
        self._parse_mco_version()

        # Parse table names and basic info
        self._parse_tables()

        # Parse index definitions
        self._parse_indexes()

        return True

    def _find_dictionary(self) -> int:
        """Find dictionary offset by searching for MCO version pattern.

        MCO version format: major(u16), minor(u16), build(u16)
        Valid ranges: major 5-10, minor 0-10, build 1000-3000

        Returns the conventional dictionary offset used for schema detection:
        - 0x0600 for Hero5/6/7/8/9/MAX (MCO 5.x or early 7.x)
        - 0x0C08 for Hero10/11/12/13/MAX2 (MCO 7.x)
        """
        # Check common offsets first - MCO version is at offset +8 from these positions
        for candidate, version_offset in [(0x0C08, 0x08), (0x0600, 0x08)]:
            if candidate + 0x20 > len(self.data):
                continue

            major = self.reader.read_u16(candidate + version_offset)
            minor = self.reader.read_u16(candidate + version_offset + 2)
            build = self.reader.read_u16(candidate + version_offset + 4)

            if 5 <= major <= 10 and minor <= 10 and 1000 <= build < 3000:
                return candidate

        # Fallback: scan for version pattern
        for offset in range(0x0400, min(0x2000, len(self.data) - 8), 8):
            major = self.reader.read_u16(offset)
            minor = self.reader.read_u16(offset + 2)
            build = self.reader.read_u16(offset + 4)

            if 5 <= major <= 10 and minor <= 10 and 1000 <= build < 3000:
                return offset - 0x08  # Version is at +0x08

        return 0x0C08  # Default fallback

    def _parse_mco_version(self):
        """Parse MCO version from dictionary header."""
        base = self.dict_offset + 0x08
        self.mco_version.major = self.reader.read_u16(base)
        self.mco_version.minor = self.reader.read_u16(base + 2)
        self.mco_version.build = self.reader.read_u16(base + 4)

    def _parse_tables(self):
        """Parse table definitions from dictionary."""
        # Find table names in data
        for name, table_id in self.TABLE_IDS.items():
            name_bytes = name.encode() + b'\x00'
            pos = self.data.find(name_bytes)
            if pos != -1:
                table = TableDef(name=name, table_id=table_id)
                self.tables[name] = table

        # Detect record sizes based on schema version
        self._detect_record_sizes()

    def _detect_record_sizes(self):
        """Detect record sizes based on MCO version and schema markers."""
        # Hero5/6/7: MCO 5.x, no camera_model field
        # Hero8/9/MAX: MCO 7.x, has camera_model, dict at 0x0600
        # Hero10+: MCO 7.x, has camera_model, dict at 0x0C00
        # MAX2: MCO 7.x, dict at 0x0C00, 143-byte single_ex

        has_camera_model = b'camera_model' in self.data
        has_vmoment = b'vmoment' in self.data
        is_max2 = b'AX2\x00' in self.data

        if self.dict_offset < 0x0800:
            # Dictionary at 0x0600
            if has_camera_model:
                # Hero8/9/MAX
                sizes = {'mdb_single_ex': 136, 'mdb_grouped_ex': 73}
            else:
                # Hero5/6/7
                sizes = {'mdb_single_ex': 78, 'mdb_grouped_ex': 57}
        else:
            # Dictionary at 0x0C00
            if is_max2:
                sizes = {'mdb_single_ex': 143, 'mdb_grouped_ex': 73}
            else:
                # Hero10/11/12/13
                sizes = {'mdb_single_ex': 134, 'mdb_grouped_ex': 73}

        # Update table definitions
        for name, size in sizes.items():
            if name in self.tables:
                self.tables[name].record_size = size

    def _parse_indexes(self):
        """Parse index definitions from dictionary."""
        index_names = [
            'mdb_global.autoid',
            'mdb_single.fh_indx',
            'mdb_single_ex.fh_indx',
            'mdb_single_ex.dno_gno_tag_cnt_indx',
            'mdb_grouped_ex.dt_fh_indx',
            'mdb_grouped_ex.fh_indx',
        ]

        for name in index_names:
            name_bytes = name.encode() + b'\x00'
            pos = self.data.find(name_bytes)
            if pos != -1:
                parts = name.split('.')
                idx = IndexDef(
                    name=name,
                    table_name=parts[0],
                    field_name=parts[1] if len(parts) > 1 else ""
                )
                self.indexes.append(idx)

    def get_schema_version(self) -> str:
        """Get human-readable schema version string."""
        has_camera_model = b'camera_model' in self.data
        has_vmoment = b'vmoment' in self.data
        is_max2 = b'AX2\x00' in self.data

        if self.dict_offset < 0x0800:
            if has_camera_model:
                return "hero8"
            return "hero5"
        else:
            if is_max2:
                return "max2"
            if has_vmoment:
                return "hero11+"
            return "hero10"


# =============================================================================
# B-Tree Traverser
# =============================================================================

class BTreeTraverser:
    """Traverse B-tree indexes to find valid records.

    B-tree structure:
    - Page kind 2 = BTREE_LEAF (contains actual entries)
    - Page kind 3 = BTREE_NODE (internal nodes with child pointers)

    For file handle indexes, entries are 8-byte file handles.
    """

    def __init__(self, data: bytes, page_size: int = 512):
        self.data = data
        self.page_size = page_size
        self.reader = BufferReader(data)

    def find_file_handles(self, schema_version: str) -> Set[int]:
        """Find all valid file handles from B-tree index.

        Scans B-tree pages and extracts file handles that match
        the expected pattern (valid directory, file number).
        """
        handles = set()

        # Determine search range based on schema
        # All schemas use 512-byte page boundaries for B-tree pages
        search_start, search_end = 0x0200, len(self.data)

        # Scan for B-tree pages at page boundaries
        offset = search_start
        while offset + 16 <= search_end:  # Need at least 16 bytes for header + some data
            kind = self.data[offset] & 0x0F

            if kind in [PageKind.BTREE_LEAF, PageKind.BTREE_NODE]:
                # Extract file handles from this page
                page_handles = self._extract_handles_from_page(offset)
                handles.update(page_handles)

            offset += self.page_size

        return handles

    def _extract_handles_from_page(self, page_offset: int) -> Set[int]:
        """Extract valid file handles from a B-tree page."""
        handles = set()

        # Skip page header (8 bytes)
        data_start = page_offset + 8
        data_end = min(page_offset + self.page_size, len(self.data))

        # Scan for 8-byte file handles
        for offset in range(data_start, data_end - 8, 8):
            fh = self.reader.read_u64(offset)

            if fh == 0:
                continue

            # Validate file handle pattern
            dir_no = (fh >> 32) & 0xFF
            file_no = fh & 0xFFFF
            base_file_no = file_no & 0x3FFF
            type_flag = (fh >> 56) & 0xFF

            # Check for sentinel markers (0xffff in bytes 2-3 indicates invalid entry)
            sentinel_check = (fh >> 16) & 0xFFFF
            if sentinel_check == 0xFFFF:
                continue

            # Valid: dir 100-999 (but not 255 which is sentinel), base file 1-9999, type 0-3
            # Note: dir 255 (0xFF) is used as invalid/sentinel marker
            if 100 <= dir_no <= 999 and dir_no != 255 and 1 <= base_file_no <= 9999 and type_flag <= 3:
                handles.add(fh)

        return handles


# =============================================================================
# Record Parser
# =============================================================================

class RecordParser:
    """Schema-driven record parser.

    Parses records using field definitions from dictionary,
    handling OID prefix and different schema versions.
    """

    OID_SIZE = 8  # OID prefix before record data

    def __init__(self, schema_version: str):
        self.schema_version = schema_version
        self.is_360 = schema_version == "max2"

    def parse_single_ex(self, data: bytes) -> Optional[MdbSingleEx]:
        """Parse mdb_single_ex record."""
        if len(data) < 32:
            return None

        reader = BufferReader(data, self.OID_SIZE)
        record = MdbSingleEx()

        # Dispatch to version-specific parser
        if self.schema_version == "hero5":
            return self._parse_single_ex_hero5(data, record)
        elif self.schema_version == "hero8":
            return self._parse_single_ex_hero8(reader, record)
        elif self.schema_version == "max2":
            return self._parse_single_ex_max2(reader, record)
        else:
            return self._parse_single_ex_hero11(reader, record)

    def _parse_single_ex_hero5(self, data: bytes, record: MdbSingleEx) -> Optional[MdbSingleEx]:
        """Parse Hero5/6/7 record (no OID prefix, different layout)."""
        reader = BufferReader(data, 0)  # No OID offset for Hero5

        # Find file_handle by pattern matching
        for i in range(0, min(len(data) - 8, 32), 4):
            val = reader.read_u64(i)
            dir_no = (val >> 32) & 0xFF
            file_no = val & 0xFFFF
            if 100 <= dir_no <= 999 and 1 <= file_no <= 9999:
                record.file_handle = val
                break

        if record.file_handle == 0:
            return None

        record.file_type_ex = reader.read_u32(0)
        record.camera_model = "Hero5/6/7"

        # Find datetime by pattern
        for i in range(16, min(len(data) - 7, 80)):
            year = reader.read_u16(i)
            month = reader.read_u8(i + 2)
            day = reader.read_u8(i + 3)
            if 30 <= year <= 50 and 1 <= month <= 12 and 1 <= day <= 31:
                record.ctm = self._read_datetime(reader, i)
                break

        return record

    def _parse_single_ex_hero8(self, reader: BufferReader, record: MdbSingleEx) -> Optional[MdbSingleEx]:
        """Parse Hero8/9/MAX record."""
        record.duration = reader.read_u32(20)
        record.file_type_ex = reader.read_u32(28)
        record.file_handle = reader.read_u64(32)
        record.size = reader.read_u64(8)
        record.ctm = self._read_datetime_hero8(reader, 62)
        record.latm = self._read_datetime_hero8(reader, 76)
        record.dir_no = reader.read_u16(86)
        record.avc_profile = reader.read_u8(80)
        record.avc_level = reader.read_u8(81)
        record.camera_model = reader.read_string_segments(123, 20, min_segment_len=2)

        return record if record.file_handle else None

    def _parse_single_ex_max2(self, reader: BufferReader, record: MdbSingleEx) -> Optional[MdbSingleEx]:
        """Parse MAX2 record (143 bytes)."""
        record.file_handle = reader.read_u64(0)
        record.size = reader.read_u64(16)
        record.ctm = self._read_datetime(reader, 58)
        record.latm = self._read_datetime(reader, 72)
        record.camera_model = reader.read_cstring(128, 30)
        record.file_type_ex = 0x20001000  # Video 360

        duration = reader.read_u64(8)
        record.duration = duration if duration < 1_000_000_000 else 0

        return record if record.file_handle else None

    def _parse_single_ex_hero11(self, reader: BufferReader, record: MdbSingleEx) -> Optional[MdbSingleEx]:
        """Parse Hero10/11/12/13 record (134 bytes)."""
        record.duration = reader.read_u64(0)
        record.size = reader.read_u64(8)
        record.file_handle = reader.read_u64(16)
        record.file_type_ex = reader.read_u32(36)
        record.ctm = self._read_datetime(reader, 52)
        record.latm = self._read_datetime(reader, 66)
        record.tag_cnt = reader.read_u16(60)
        record.chp_cnt = reader.read_u16(62)
        record.grp_no = reader.read_u16(64)
        record.dir_no = reader.read_u16(76)
        record.has_hdr = reader.read_u8(85)
        record.avc_level = reader.read_u8(88)
        record.avc_profile = reader.read_u8(89)
        record.has_eis = reader.read_u8(92)
        record.projection = reader.read_u8(94)
        record.lens_config = reader.read_u8(96)
        record.camera_model = reader.read_string_segments(97, 30, min_segment_len=2)
        record.sub_model = reader.read_string_segments(128, 16, min_segment_len=2)
        record.fov = reader.read_u8(129)

        return record if record.file_handle else None

    def parse_grouped_ex(self, data: bytes) -> Optional[MdbGroupedEx]:
        """Parse mdb_grouped_ex record."""
        if len(data) < 50:
            return None

        reader = BufferReader(data, self.OID_SIZE)
        record = MdbGroupedEx()

        record.file_handle = reader.read_u64(0)
        record.frame_rate_timescale = reader.read_u32(8)
        record.frame_rate_duration = reader.read_u32(12)
        record.n_elems = reader.read_u32(16)
        record.grp_ctm = self._read_datetime(reader, 20)
        record.grp_no = reader.read_u16(28)
        record.width = reader.read_u16(30)
        record.height = reader.read_u16(32)
        record.f_is_subsample = reader.read_u8(52)
        record.f_is_progressive = reader.read_u8(53)

        # GUSI (16 bytes at offset 36)
        gusi_raw = reader.read_bytes(36, 16)
        if len(gusi_raw) >= 16:
            record.gusi = gusi_raw.hex()

        # GUMI (16 bytes at offset 57)
        gumi_raw = reader.read_bytes(57, 16)
        if len(gumi_raw) >= 16:
            record.gumi = gumi_raw.hex()

        return record if record.file_handle else None

    def _read_datetime(self, reader: BufferReader, offset: int) -> DateTime:
        """Read DateTime (7 bytes) - year as offset from 1980."""
        dt = DateTime()
        dt.dt.year = reader.read_u16(offset)
        dt.dt.month = reader.read_u8(offset + 2)
        dt.dt.day = reader.read_u8(offset + 3)
        dt.tm.minute = reader.read_u8(offset + 4)
        dt.tm.hour = reader.read_u8(offset + 5)
        dt.tm.second = reader.read_u8(offset + 6)
        return dt

    def _read_datetime_hero8(self, reader: BufferReader, offset: int) -> DateTime:
        """Read DateTime for Hero8 - year as actual year, convert to offset."""
        dt = DateTime()
        actual_year = reader.read_u16(offset)
        dt.dt.year = actual_year - 1980 if actual_year >= 1980 else 0
        dt.dt.month = reader.read_u8(offset + 2)
        dt.dt.day = reader.read_u8(offset + 3)
        dt.tm.minute = reader.read_u8(offset + 4)
        dt.tm.hour = reader.read_u8(offset + 5)
        dt.tm.second = reader.read_u8(offset + 6)
        return dt


# =============================================================================
# Main Parser
# =============================================================================

class GoproMDBParser:
    """Main parser for GoPro Media Database files."""

    def __init__(self, filepath: str):
        self.filepath = Path(filepath)
        self.data: bytes = b''
        self.file_size: int = 0

        # Parsed components
        self.header_valid: bool = False
        self.db_version = DbVersion()
        self.mco_version = MCOVersion()
        self.schema_version: str = "unknown"
        self.dictionary_offset: int = 0
        self.page_size: int = 512

        # Records
        self.singles_ex: List[MdbSingleEx] = []
        self.grouped_ex: List[MdbGroupedEx] = []

        # Internal
        self._dict_parser: Optional[DictionaryParser] = None

    def parse(self) -> bool:
        """Parse the database file."""
        with open(self.filepath, 'rb') as f:
            self.data = f.read()

        self.file_size = len(self.data)

        if self.file_size < 0x500:
            return False

        # Validate header
        self._parse_header()

        # Parse dictionary/schema
        self._dict_parser = DictionaryParser(self.data)
        self._dict_parser.parse()

        self.mco_version = self._dict_parser.mco_version
        self.dictionary_offset = self._dict_parser.dict_offset
        self.schema_version = self._dict_parser.get_schema_version()

        # Parse version info
        reader = BufferReader(self.data)
        self.db_version.major = reader.read_u16(0x400)
        self.db_version.minor = reader.read_u16(0x402)

        # Find records via B-tree
        self._find_records()

        return True

    def _parse_header(self):
        """Validate file header."""
        expected = bytes([0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF])
        self.header_valid = self.data[:11] == expected

    def _find_records(self):
        """Find and parse all records."""
        # Get file handles from B-tree
        btree = BTreeTraverser(self.data, self.page_size)
        file_handles = btree.find_file_handles(self.schema_version)

        # Create record parser
        parser = RecordParser(self.schema_version)

        # Find record slots and parse
        self._find_and_parse_slots(file_handles, parser)

    def _find_and_parse_slots(self, file_handles: Set[int], parser: RecordParser):
        """Find record slots and parse matching records."""
        reader = BufferReader(self.data)

        # Scan for record slots
        # Note: Hero8 uses 128-byte aligned slots; MAX2 uses 8-byte alignment
        if self.schema_version in ["hero5", "hero8"]:
            scan_start = 0x1800 if self.dictionary_offset < 0x0800 else 0x2800
            slot_step = 128
        elif self.schema_version == "max2":
            scan_start = 0x2800
            slot_step = 8
        else:  # hero11+
            scan_start = 0x2800
            slot_step = 8  # Use finer granularity to catch all records
        matched_handles = set()

        for offset in range(scan_start, self.file_size - 16, slot_step):
            kind = self.data[offset] & 0x0F
            table_id = reader.read_u16(offset + 2)
            record_size = reader.read_u32(offset + 4)

            # Valid record slot?
            if kind != 0 or table_id not in [3, 4] or not (50 < record_size < 200):
                continue

            # Extract record data
            data_start = offset + 16
            data_end = min(data_start + record_size + 32, self.file_size)
            record_data = self.data[data_start:data_end]

            if table_id == 3:  # mdb_single_ex
                # Check if file handle is in B-tree index
                fh = self._extract_file_handle(record_data, parser)
                if fh and fh in file_handles and fh not in matched_handles:
                    matched_handles.add(fh)
                    record = parser.parse_single_ex(record_data)
                    if record:
                        self.singles_ex.append(record)

            elif table_id == 4:  # mdb_grouped_ex
                record = parser.parse_grouped_ex(record_data)
                if record:
                    # For hero8/hero9/max schema, grouped_ex uses internal IDs not file handles
                    # so don't filter by B-tree. For hero11+, do filter.
                    if self.schema_version in ["hero5", "hero8"]:
                        self.grouped_ex.append(record)
                    elif record.file_handle in file_handles:
                        self.grouped_ex.append(record)

        # For Hero5/6/7: Create minimal records for handles not found in slots
        # These databases often have file handles only in the B-tree
        if self.schema_version == "hero5":
            for fh in file_handles:
                if fh not in matched_handles:
                    # Create minimal record with just the file handle
                    record = MdbSingleEx()
                    record.file_handle = fh
                    record.camera_model = "Hero5/6/7"
                    self.singles_ex.append(record)

    def _extract_grouped_file_handle(self, data: bytes) -> Optional[int]:
        """Extract file handle from grouped_ex record data."""
        if len(data) < 16:
            return None
        reader = BufferReader(data)
        # File handle is at OID_SIZE + 0 = offset 8
        fh = reader.read_u64(8)
        dir_no = (fh >> 32) & 0xFF
        base_file = fh & 0x3FFF
        if 100 <= dir_no <= 999 and 1 <= base_file <= 9999:
            return fh
        return None

    def _extract_file_handle(self, data: bytes, parser: RecordParser) -> Optional[int]:
        """Extract file handle from record data for B-tree matching."""
        if len(data) < 32:
            return None

        reader = BufferReader(data)

        # Try known offsets based on schema
        if self.schema_version == "hero5":
            offsets = [8, 0, 16]
        elif self.schema_version == "hero8":
            offsets = [40, 32, 24]  # u_offset 32 + OID 8
        elif self.schema_version == "max2":
            offsets = [8, 0]  # u_offset 0 + OID 8
        else:
            offsets = [24, 16, 8]  # u_offset 16 + OID 8

        for off in offsets:
            if off + 8 <= len(data):
                fh = reader.read_u64(off)
                dir_no = (fh >> 32) & 0xFF
                base_file = fh & 0x3FFF
                if 100 <= dir_no <= 999 and 1 <= base_file <= 9999:
                    return fh

        return None

    # =========================================================================
    # Output Methods
    # =========================================================================

    def print_summary(self):
        """Print compact summary with chapter grouping."""
        is_360 = self.schema_version == "max2"

        # Build grouped_ex lookup
        group_lookup = {g.file_handle: g for g in self.grouped_ex if g.file_handle}

        if not self.singles_ex:
            print(f"No media files in {self.filepath}")
            return

        # Group by base file number
        from collections import defaultdict
        file_groups = defaultdict(list)

        for rec in self.singles_ex:
            if rec.file_handle:
                dir_no = (rec.file_handle >> 32) & 0xFF
                base_file = rec.file_handle & 0x3FFF
                chapter = ((rec.file_handle & 0xFFFF) >> 14 & 0x3) + 1
                file_groups[(dir_no, base_file)].append((chapter, rec))
            else:
                file_groups[(0, id(rec))].append((1, rec))

        # Sort chapters within each group
        for key in file_groups:
            file_groups[key].sort(key=lambda x: x[0])

        # Print header
        print(f"{'Filename':<28} {'Date/Time':<20} {'Size':>10} {'Duration':>10} {'Resolution':>12} {'Codec':<6}")
        print("-" * 92)

        # Sort groups and print
        sorted_groups = sorted(file_groups.items(),
                               key=lambda x: x[1][0][1].file_handle if x[1][0][1].file_handle else 0)

        for (dir_no, base_file), chapters in sorted_groups:
            for idx, (chapter, rec) in enumerate(chapters):
                is_child = idx > 0

                # Filename
                if rec.file_handle:
                    fh_info = decode_file_handle(rec.file_handle, is_360)
                    filename = f"  └─ {fh_info['filename']}" if is_child else fh_info['estimated_path']
                else:
                    filename = "Unknown"

                # Date/Time
                if rec.ctm and rec.ctm.dt.year > 0:
                    year = rec.ctm.dt.year + 1980
                    datetime_str = f"{year}-{rec.ctm.dt.month:02d}-{rec.ctm.dt.day:02d} " \
                                   f"{rec.ctm.tm.hour:02d}:{rec.ctm.tm.minute:02d}:{rec.ctm.tm.second:02d}"
                else:
                    datetime_str = "-"

                # Size
                if rec.size:
                    if rec.size >= 1024**3:
                        size_str = f"{rec.size / 1024**3:.1f} GB"
                    else:
                        size_str = f"{rec.size / 1024**2:.1f} MB"
                else:
                    size_str = "-"

                # Duration
                if rec.duration:
                    secs = rec.duration // 1000
                    mins, secs = divmod(secs, 60)
                    hours, mins = divmod(mins, 60)
                    duration_str = f"{hours}:{mins:02d}:{secs:02d}" if hours else f"{mins}:{secs:02d}"
                else:
                    duration_str = "-"

                # Resolution
                grp = group_lookup.get(rec.file_handle)
                width = grp.width if grp and grp.width else rec.width
                height = grp.height if grp and grp.height else rec.height
                fps = grp.frame_rate_timescale / grp.frame_rate_duration if grp and grp.frame_rate_duration else 0

                if width and height:
                    resolution_str = f"{width}x{height}@{fps:.0f}" if fps else f"{width}x{height}"
                else:
                    resolution_str = "-"

                # Codec
                codec = self._get_codec(rec)

                print(f"{filename:<28} {datetime_str:<20} {size_str:>10} {duration_str:>10} {resolution_str:>12} {codec:<6}")

    def _get_codec(self, rec: MdbSingleEx) -> str:
        """Determine codec from record."""
        file_type = FILE_TYPES.get(rec.file_type_ex, "")
        if "Photo" in file_type:
            return "JPEG"
        if rec.file_type_ex == 0x20001000 or self.schema_version == "max2":
            return "HEVC"
        if rec.avc_profile > 0:
            return "AVC"
        return "HEVC"

    def print_verbose(self):
        """Print detailed verbose output."""
        print(f"=== GoPro Media Database ===")
        print(f"File: {self.filepath}")
        print(f"Size: {self.file_size} bytes")
        print(f"Header valid: {self.header_valid}")
        print(f"Schema version: {self.schema_version}")
        print(f"DB Version: {self.db_version.major}.{self.db_version.minor}")
        print(f"MCO Version: {self.mco_version}")
        print(f"Dictionary: 0x{self.dictionary_offset:04X}")
        print()

        is_360 = self.schema_version == "max2"

        if self.singles_ex:
            print(f"=== Media Files ({len(self.singles_ex)}) ===")
            for i, rec in enumerate(self.singles_ex):
                file_type = FILE_TYPES.get(rec.file_type_ex, f"Type {rec.file_type_ex}")
                model = f"{rec.camera_model} {rec.sub_model}".strip()
                print(f"  [{i}] {file_type}: {model}")
                if rec.width and rec.height:
                    print(f"      Resolution: {rec.width}x{rec.height}")
                if rec.duration:
                    print(f"      Duration: {rec.duration/1000:.1f}s")
                if rec.size:
                    print(f"      Size: {rec.size/1024**2:.1f} MB")
                if rec.file_handle:
                    fh = decode_file_handle(rec.file_handle, is_360)
                    print(f"      File: {fh['estimated_path']}")
                if rec.ctm and rec.ctm.dt.year > 0:
                    year = rec.ctm.dt.year + 1980
                    print(f"      Created: {year}-{rec.ctm.dt.month:02d}-{rec.ctm.dt.day:02d} "
                          f"{rec.ctm.tm.hour:02d}:{rec.ctm.tm.minute:02d}:{rec.ctm.tm.second:02d}")

        if self.grouped_ex:
            print(f"\n=== Video Groups ({len(self.grouped_ex)}) ===")
            for i, rec in enumerate(self.grouped_ex):
                fps = rec.frame_rate_timescale / rec.frame_rate_duration if rec.frame_rate_duration else 0
                print(f"  [{i}] {rec.width}x{rec.height} @ {fps:.2f}fps")
                print(f"      Group: {rec.grp_no}, Elements: {rec.n_elems}")
                if rec.file_handle:
                    fh = decode_file_handle(rec.file_handle, is_360)
                    print(f"      File: {fh['estimated_path']}")
                if rec.gusi:
                    print(f"      GUSI: {rec.gusi}")
                if rec.gumi:
                    print(f"      GUMI: {rec.gumi}")

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON export."""
        is_360 = self.schema_version == "max2"

        def datetime_to_dict(dt: DateTime) -> dict:
            if not dt or dt.dt.year == 0:
                return None
            return {
                'year': dt.dt.actual_year,
                'month': dt.dt.month,
                'day': dt.dt.day,
                'hour': dt.tm.hour,
                'minute': dt.tm.minute,
                'second': dt.tm.second,
            }

        def single_to_dict(rec: MdbSingleEx) -> dict:
            fh_info = decode_file_handle(rec.file_handle, is_360) if rec.file_handle else None
            return {
                'file_handle': rec.file_handle,
                'file_handle_hex': f"0x{rec.file_handle:016x}" if rec.file_handle else None,
                'file_info': fh_info,
                'file_type_ex': rec.file_type_ex,
                'file_type': FILE_TYPES.get(rec.file_type_ex, f"Unknown ({rec.file_type_ex})"),
                'duration_ms': rec.duration,
                'size': rec.size,
                'ctm': datetime_to_dict(rec.ctm),
                'latm': datetime_to_dict(rec.latm),
                'camera_model': rec.camera_model,
                'sub_model': rec.sub_model,
                'dir_no': rec.dir_no,
                'grp_no': rec.grp_no,
                'width': rec.width,
                'height': rec.height,
                'avc_profile': rec.avc_profile,
                'avc_level': rec.avc_level,
                'has_eis': rec.has_eis,
                'tag_cnt': rec.tag_cnt,
                'chp_cnt': rec.chp_cnt,
                'projection': rec.projection,
                'lens_config': rec.lens_config,
                'fov': rec.fov,
                'has_hdr': rec.has_hdr,
            }

        def grouped_to_dict(rec: MdbGroupedEx) -> dict:
            fh_info = decode_file_handle(rec.file_handle, is_360) if rec.file_handle else None
            fps = rec.frame_rate_timescale / rec.frame_rate_duration if rec.frame_rate_duration else 0
            return {
                'file_handle': rec.file_handle,
                'file_handle_hex': f"0x{rec.file_handle:016x}" if rec.file_handle else None,
                'file_info': fh_info,
                'frame_rate_timescale': rec.frame_rate_timescale,
                'frame_rate_duration': rec.frame_rate_duration,
                'frame_rate_fps': round(fps, 2),
                'n_elems': rec.n_elems,
                'grp_no': rec.grp_no,
                'grp_ctm': datetime_to_dict(rec.grp_ctm),
                'width': rec.width,
                'height': rec.height,
                'f_is_progressive': rec.f_is_progressive,
                'f_is_subsample': rec.f_is_subsample,
                'gusi': rec.gusi if rec.gusi else None,
                'gumi': rec.gumi if rec.gumi else None,
            }

        return {
            'file': str(self.filepath),
            'schema_version': self.schema_version,
            'mco_version': str(self.mco_version),
            'singles_ex': [single_to_dict(s) for s in self.singles_ex],
            'grouped_ex': [grouped_to_dict(g) for g in self.grouped_ex],
        }

    def to_json(self, indent: int = 2) -> str:
        """Convert to JSON string."""
        return json.dumps(self.to_dict(), indent=indent, default=str)


# =============================================================================
# CLI Interface
# =============================================================================

def main():
    import argparse

    argparser = argparse.ArgumentParser(description='Parse GoPro Media Database files')
    argparser.add_argument('database', help='Path to mdb*.db file')
    argparser.add_argument('-v', '--verbose', action='store_true', help='Verbose output')
    argparser.add_argument('-j', '--json', action='store_true', help='JSON output')

    args = argparser.parse_args()

    parser = GoproMDBParser(args.database)
    if not parser.parse():
        print(f"Error: Failed to parse {args.database}")
        return 1

    if args.json:
        print(parser.to_json())
    elif args.verbose:
        parser.print_verbose()
    else:
        parser.print_summary()

    return 0


if __name__ == '__main__':
    exit(main())
