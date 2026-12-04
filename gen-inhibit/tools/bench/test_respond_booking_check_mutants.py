#!/usr/bin/env python3
"""Mutants of respond_booking_check.py (spec 12.1's void-arm rule, 2026-12-04): runs
test_respond_booking_check.py --mutants, so a run over every *_mutants.py file runs them too.
Exit 0 when every mutant is killed by a check and the control passes.

    python3.13 -B test_respond_booking_check_mutants.py
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

if __name__ == "__main__":
    sys.exit(subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_respond_booking_check.py"),
                             "--mutants"]).returncode)
