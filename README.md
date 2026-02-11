# GoPro Media Database Parser

A Python library and CLI tool for parsing GoPro's media database files (`mdb*.db`). These database files are stored on GoPro SD cards and contain metadata about all recorded media files.

## Features

- Parse media metadata from GoPro database files
- Support for all modern GoPro cameras (Hero5 through Hero13, MAX, MAX2)
- Extract file information, timestamps, resolution, frame rate, codec details
- Support for chaptered recordings and 360 video files
- Multiple output formats: summary table, verbose details, JSON
- Pure Python with no external dependencies

## Installation

```bash
# Clone the repository
git clone https://github.com/hypoxic/gopro-mdb-parser.git
cd gopro-mdb-parser
```

Requires Python 3.8 or later. No additional dependencies needed.

## Usage

### Command Line

```bash
# Basic summary output
python gpmdb.py /path/to/DCIM/mdb.db

# Verbose output with all details
python gpmdb.py -v /path/to/DCIM/mdb.db

# JSON output
python gpmdb.py -j /path/to/DCIM/mdb.db
```

### Example Output

```
Filename                     Date/Time            Size     Duration   Resolution   Codec
--------------------------------------------------------------------------------------------
100GOPRO/GX019781.MP4        2024-02-08 16:49:10   14.9 MB    0:02      1920x1080@60  HEVC
100GOPRO/GX019782.MP4        2024-02-08 16:52:33   89.2 MB    0:15      2704x1520@60  HEVC
  └─ GX029782.MP4            2024-02-08 16:52:48   91.1 MB    0:15      2704x1520@60  HEVC
```

Chaptered recordings (files that span multiple segments due to 4GB file size limits) are automatically grouped together.

### Python API

```python
from gpmdb import GoproMDBParser, decode_file_handle

# Parse a database file
parser = GoproMDBParser('/path/to/DCIM/mdb.db')
parser.parse()

# Access parsed records
for record in parser.singles_ex:
    file_info = decode_file_handle(record.file_handle)
    print(f"{file_info['estimated_path']}: {record.duration}ms, {record.size} bytes")
    print(f"  Camera: {record.camera_model} {record.sub_model}")
    print(f"  Created: {record.ctm.dt.actual_year}-{record.ctm.dt.month:02d}-{record.ctm.dt.day:02d}")

# Access video group information (resolution, frame rate, etc.)
for group in parser.grouped_ex:
    fps = group.frame_rate_timescale / group.frame_rate_duration
    print(f"Video: {group.width}x{group.height} @ {fps:.2f}fps")
    if group.gumi:
        print(f"  GUMI: {group.gumi}")

# Export as JSON
json_data = parser.to_json(indent=2)

# Or as a dictionary
data_dict = parser.to_dict()
```

### Database Location

The media database file is typically located at:
- **SD Card**: `DCIM/mdb.db` or `DCIM/mdb0.db`

## Supported Cameras

| Camera | Schema Version | Tested |
|--------|---------------|--------|
| Hero5 Black | hero5 | Yes |
| Hero6 Black | hero5 | Yes |
| Hero7 Black | hero5 | Yes |
| Hero8 Black | hero8 | Yes |
| Hero9 Black | hero8 | Yes |
| Hero10 Black | hero11+ | Yes |
| Hero11 Black | hero11+ | Yes |
| Hero11 Black Mini | hero11+ | Yes |
| Hero12 Black | hero11+ | Yes |
| Hero13 Black | hero11+ | Yes |
| MAX | hero8 | Yes |
| MAX 2 | max2 | Yes |

## Data Structures

### MdbSingleEx

Contains metadata for each media file:

| Field | Description |
|-------|-------------|
| `file_handle` | Unique file identifier (encodes directory, file number, chapter) |
| `file_type_ex` | File type (video, photo, timelapse, etc.) |
| `duration` | Duration in milliseconds |
| `size` | File size in bytes |
| `ctm` | Creation timestamp |
| `latm` | Last access timestamp |
| `camera_model` | Camera model (e.g., "HERO11") |
| `sub_model` | Sub-model (e.g., "Black") |
| `width`, `height` | Resolution |
| `avc_profile`, `avc_level` | Codec profile/level |
| `projection` | Projection type (standard, 360, etc.) |
| `has_eis` | Electronic image stabilization flag |
| `has_hdr` | HDR recording flag |
| `fov` | Field of view setting |
| `lens_config` | Lens configuration |

### MdbGroupedEx

Contains video group/chapter information:

| Field | Description |
|-------|-------------|
| `file_handle` | File identifier |
| `frame_rate_timescale` | Frame rate numerator (e.g., 60000) |
| `frame_rate_duration` | Frame rate denominator (e.g., 1001) |
| `width`, `height` | Video resolution |
| `n_elems` | Number of elements in group |
| `grp_no` | Group number |
| `gusi` | GoPro Unique Segment Identifier |
| `gumi` | Globally Unique Media Identifier |

### File Handle Decoding

File handles encode the file location:

```python
from gpmdb import decode_file_handle

info = decode_file_handle(0x0100006400002635)
# {
#   'directory': '100GOPRO',
#   'file_number': 9781,
#   'chapter': 1,
#   'filename': 'GX019781.MP4',
#   'estimated_path': '100GOPRO/GX019781.MP4'
# }
```

Chaptered recordings (when a video exceeds ~4GB) share the same base file number but have different chapter numbers:
- `GX010001.MP4` - Chapter 1
- `GX020001.MP4` - Chapter 2

## JSON Output Format

```json
{
  "file": "/path/to/mdb.db",
  "schema_version": "hero11+",
  "mco_version": "7.1.1793",
  "singles_ex": [
    {
      "file_handle": 72058023534667317,
      "file_handle_hex": "0x0100006400002635",
      "file_info": {
        "directory": "100GOPRO",
        "file_number": 9781,
        "chapter": 1,
        "filename": "GX019781.MP4",
        "estimated_path": "100GOPRO/GX019781.MP4"
      },
      "file_type": "Video",
      "duration_ms": 2786,
      "size": 15643625,
      "ctm": {"year": 2024, "month": 2, "day": 8, "hour": 16, "minute": 49, "second": 10},
      "camera_model": "HERO11",
      "sub_model": "Black",
      "width": 1920,
      "height": 1080,
      "projection": 9,
      "has_eis": 0,
      "has_hdr": 0
    }
  ],
  "grouped_ex": [...]
}
```

## Technical Details

GoPro cameras use McObject's eXtremeDB embedded database to store media metadata. The database contains:

- **Dictionary/Schema**: Defines the structure of data tables
- **B-tree Indexes**: Used for efficient record lookup
- **Data Records**: Actual media metadata

Key characteristics:
- Little-endian byte order
- 512-byte page alignment
- Sentinel value `0xFFFFFFFF` indicates null/empty
- String fields are null-terminated within fixed-size buffers

## Contributing

Contributions are welcome! If you have database files from untested cameras, or find parsing issues, please open an issue or pull request.

### Running Tests

```bash
python validate_parser.py
```

## License

MIT License - see [LICENSE](LICENSE) file for details.

## Acknowledgments

- McObject for the eXtremeDB database engine
- The GoPro community for sharing sample files and feedback
