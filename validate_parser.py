#!/usr/bin/env python3
"""
Validator for GoPro MDB Parser

Parses all sample databases and validates output against expected values.
Run with: python3 validate_parser.py
"""

import sys
from pathlib import Path
from dataclasses import dataclass
from typing import Optional

# Add current directory to path for imports
sys.path.insert(0, str(Path(__file__).parent))

from gpmdb import GoproMDBParser, decode_file_handle


@dataclass
class ExpectedResult:
    """Expected parsing results for a sample database"""
    path: str
    schema_version: str
    mco_major: int
    mco_minor: int
    mco_build: int
    dictionary_offset: int
    singles_ex_count: int
    grouped_ex_count: int
    first_file: Optional[str] = None  # Expected first file path
    last_file: Optional[str] = None   # Expected last file path
    is_360: bool = False              # Whether this is a 360 camera


# Define expected results for each sample database
EXPECTED_RESULTS = [
    ExpectedResult(
        path="samples/hero6/mdb.db",
        schema_version="hero5",
        mco_major=5, mco_minor=0, mco_build=1784,
        dictionary_offset=0x0600,
        singles_ex_count=2,
        grouped_ex_count=0,
        first_file="128GOPRO/GX010016.MP4",
        last_file="100GOPRO/GX019702.MP4",
    ),
    ExpectedResult(
        path="samples/hero7/mdb.db",
        schema_version="hero5",
        mco_major=7, mco_minor=1, mco_build=1793,
        dictionary_offset=0x0600,
        singles_ex_count=3,
        grouped_ex_count=0,
        first_file="100GOPRO/GX019705.MP4",
        last_file="100GOPRO/GX019707.MP4",
    ),
    ExpectedResult(
        path="samples/hero8/mdb.db",
        schema_version="hero8",
        mco_major=7, mco_minor=1, mco_build=1793,
        dictionary_offset=0x0600,
        singles_ex_count=1,
        grouped_ex_count=0,
        first_file="100GOPRO/GX019701.MP4",
        last_file="100GOPRO/GX019701.MP4",
    ),
    ExpectedResult(
        path="samples/hero9/mdb.db",
        schema_version="hero8",
        mco_major=7, mco_minor=1, mco_build=1793,
        dictionary_offset=0x0600,
        singles_ex_count=2,
        grouped_ex_count=1,
        first_file="100GOPRO/GX012499.MP4",
        last_file="100GOPRO/GX012501.MP4",
    ),
    ExpectedResult(
        path="samples/hero10/mdb.db",
        schema_version="hero11+",
        mco_major=7, mco_minor=1, mco_build=1793,
        dictionary_offset=0x0C08,
        singles_ex_count=32,
        grouped_ex_count=3,
        first_file="100GOPRO/GX013227.MP4",
        last_file="100GOPRO/GX019759.MP4",
    ),
    ExpectedResult(
        path="samples/hero11/mdb_clean.db",
        schema_version="hero11+",
        mco_major=7, mco_minor=1, mco_build=1793,
        dictionary_offset=0x0C08,
        singles_ex_count=2,
        grouped_ex_count=2,
        first_file="100GOPRO/GX019781.MP4",
        last_file="100GOPRO/GX019782.MP4",
    ),
    ExpectedResult(
        path="samples/hero11/mdb_dirty.db",
        schema_version="hero11+",
        mco_major=7, mco_minor=1, mco_build=1793,
        dictionary_offset=0x0C08,
        singles_ex_count=1,
        grouped_ex_count=2,
        first_file="100GOPRO/GX010069.MP4",
        last_file="100GOPRO/GX010069.MP4",
    ),
    ExpectedResult(
        path="samples/hero11mini/mdb.db",
        schema_version="hero11+",
        mco_major=7, mco_minor=1, mco_build=1793,
        dictionary_offset=0x0C08,
        singles_ex_count=19,
        grouped_ex_count=19,
        first_file="100GOPRO/GX010073.MP4",
        last_file="100GOPRO/GX020086.MP4",
    ),
    ExpectedResult(
        path="samples/hero12/mdb.db",
        schema_version="hero11+",
        mco_major=7, mco_minor=1, mco_build=1793,
        dictionary_offset=0x0C08,
        singles_ex_count=15,
        grouped_ex_count=15,
        first_file="100GOPRO/GX010085.MP4",
        last_file="100GOPRO/GX010099.MP4",
    ),
    ExpectedResult(
        path="samples/hero13/mdb.db",
        schema_version="hero11+",
        mco_major=7, mco_minor=1, mco_build=1793,
        dictionary_offset=0x0C08,
        singles_ex_count=4,
        grouped_ex_count=4,
        first_file="100GOPRO/GX010143.MP4",
        last_file="100GOPRO/GX010146.MP4",
    ),
    ExpectedResult(
        path="samples/max/mdb.db",
        schema_version="hero8",
        mco_major=7, mco_minor=1, mco_build=1793,
        dictionary_offset=0x0600,
        singles_ex_count=3,
        grouped_ex_count=2,
        first_file="100GOPRO/GX010003.MP4",
        last_file="100GOPRO/GX020001.MP4",
    ),
    ExpectedResult(
        path="samples/max2/mdb.db",
        schema_version="max2",
        mco_major=7, mco_minor=1, mco_build=1793,
        dictionary_offset=0x0C08,
        singles_ex_count=85,
        grouped_ex_count=85,
        first_file="100GOPRO/GS012494.360",
        last_file="100GOPRO/GS022572.360",
        is_360=True,
    ),
]


class ValidationError(Exception):
    """Raised when validation fails"""
    pass


def validate_database(expected: ExpectedResult) -> list[str]:
    """
    Validate a single database against expected results.

    Returns list of error messages (empty if all passed).
    """
    errors = []

    # Check file exists
    if not Path(expected.path).exists():
        return [f"File not found: {expected.path}"]

    # Parse database
    try:
        parser = GoproMDBParser(expected.path)
        parser.parse()
    except Exception as e:
        return [f"Parse error: {e}"]

    # Validate schema version
    if parser.schema_version != expected.schema_version:
        errors.append(
            f"schema_version: got '{parser.schema_version}', "
            f"expected '{expected.schema_version}'"
        )

    # Validate MCO version
    if parser.mco_version.major != expected.mco_major:
        errors.append(
            f"mco_major: got {parser.mco_version.major}, "
            f"expected {expected.mco_major}"
        )
    if parser.mco_version.minor != expected.mco_minor:
        errors.append(
            f"mco_minor: got {parser.mco_version.minor}, "
            f"expected {expected.mco_minor}"
        )
    if parser.mco_version.build != expected.mco_build:
        errors.append(
            f"mco_build: got {parser.mco_version.build}, "
            f"expected {expected.mco_build}"
        )

    # Validate dictionary offset
    if parser.dictionary_offset != expected.dictionary_offset:
        errors.append(
            f"dictionary_offset: got 0x{parser.dictionary_offset:04X}, "
            f"expected 0x{expected.dictionary_offset:04X}"
        )

    # Validate record counts
    if len(parser.singles_ex) != expected.singles_ex_count:
        errors.append(
            f"singles_ex count: got {len(parser.singles_ex)}, "
            f"expected {expected.singles_ex_count}"
        )
    if len(parser.grouped_ex) != expected.grouped_ex_count:
        errors.append(
            f"grouped_ex count: got {len(parser.grouped_ex)}, "
            f"expected {expected.grouped_ex_count}"
        )

    # Validate file handles if records exist
    if parser.singles_ex and expected.first_file:
        file_handles = [r.file_handle for r in parser.singles_ex if r.file_handle]
        if file_handles:
            first_fh = decode_file_handle(min(file_handles), expected.is_360)
            last_fh = decode_file_handle(max(file_handles), expected.is_360)

            if first_fh['estimated_path'] != expected.first_file:
                errors.append(
                    f"first_file: got '{first_fh['estimated_path']}', "
                    f"expected '{expected.first_file}'"
                )
            if last_fh['estimated_path'] != expected.last_file:
                errors.append(
                    f"last_file: got '{last_fh['estimated_path']}', "
                    f"expected '{expected.last_file}'"
                )

    # Validate that all singles_ex have valid file handles
    for i, rec in enumerate(parser.singles_ex):
        if not rec.file_handle:
            errors.append(f"singles_ex[{i}]: missing file_handle")
        else:
            # Validate file handle structure
            dir_no = (rec.file_handle >> 32) & 0xFF
            raw_file_no = rec.file_handle & 0xFFFF
            base_file_no = raw_file_no & 0x3FFF

            if not (100 <= dir_no <= 999):
                errors.append(
                    f"singles_ex[{i}]: invalid dir_no {dir_no} "
                    f"(file_handle=0x{rec.file_handle:016x})"
                )
            if not (1 <= base_file_no <= 9999):
                errors.append(
                    f"singles_ex[{i}]: invalid file_no {base_file_no} "
                    f"(file_handle=0x{rec.file_handle:016x})"
                )

    # Validate grouped_ex records have valid data
    for i, rec in enumerate(parser.grouped_ex):
        if rec.frame_rate_timescale > 0 and rec.frame_rate_duration > 0:
            fps = rec.frame_rate_timescale / rec.frame_rate_duration
            # FPS should be reasonable (1-240)
            if not (1 <= fps <= 240):
                errors.append(
                    f"grouped_ex[{i}]: invalid fps {fps:.2f} "
                    f"(timescale={rec.frame_rate_timescale}, "
                    f"duration={rec.frame_rate_duration})"
                )

        # Resolution should be reasonable
        if rec.width > 0 and rec.height > 0:
            if rec.width > 8192 or rec.height > 8192:
                errors.append(
                    f"grouped_ex[{i}]: invalid resolution {rec.width}x{rec.height}"
                )

    return errors


def run_validation() -> bool:
    """
    Run validation on all sample databases.

    Returns True if all validations passed, False otherwise.
    """
    print("=" * 60)
    print("GoPro MDB Parser Validation")
    print("=" * 60)
    print()

    total_passed = 0
    total_failed = 0

    for expected in EXPECTED_RESULTS:
        print(f"Testing: {expected.path}")

        errors = validate_database(expected)

        if errors:
            print(f"  FAILED ({len(errors)} errors)")
            for error in errors:
                print(f"    - {error}")
            total_failed += 1
        else:
            print(f"  PASSED")
            total_passed += 1
        print()

    # Summary
    print("=" * 60)
    print(f"Results: {total_passed} passed, {total_failed} failed")
    print("=" * 60)

    return total_failed == 0


def main():
    """Main entry point"""
    success = run_validation()
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
