#!/bin/sh
# Regenerate the EE C code.
cd "$(dirname "$0")"
touch extra_ee.txt
python -I tools/recomp_ee.py ../disc/SCUS_971.42 gen --extra extra_ee.txt "$@"
