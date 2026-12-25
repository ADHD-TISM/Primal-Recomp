#!/bin/sh
# Run the game with RECOMP_DISCOVER=1: EE functions the recompiler did not know are logged and
# interpreted (runtime/interp.c) instead of ending the run. Then add all of them to extra_ee.txt,
# regenerate, rebuild and run again.
# usage: sh tools/iterate.sh <rounds> [game args...]   (run from primalrecomp/)
# GAME=<folder> (default /d/AI THIS/Primal/tests/iter, made from ../disc), ISO=<image>, LOG=<file> (default /d/AI THIS/Primal/scratch/iter.log)
rounds=$1; shift
GAME=${GAME:-/d/AI THIS/Primal/tests/iter}
ISO=${ISO:-"../Primal (USA)/SCUS-97142 (1.00).iso"}
LOG=${LOG:-/d/AI THIS/Primal/scratch/iter.log}
NEW="/d/AI THIS/Primal/scratch/new_entries.txt"
[ -d "$GAME" ] || { mkdir -p "$GAME/memcard" && cp -r ../disc/. "$GAME/"; }
export PATH="/c/RecompDev/Toolchain/bin:$PATH"
for r in $(seq 1 "$rounds"); do
  rm -f "$GAME/missing_entries.txt"
  RECOMP_DISCOVER=1 timeout ${SECS:-120} build/primal.exe "$@" --image "$ISO" "$GAME" > "$LOG" 2>&1
  code=$?
  echo "round $r: exit $code"
  [ -s "$GAME/missing_entries.txt" ] || break
  grep -q "^00[1-4]" "$GAME/missing_entries.txt" || { echo "stopped on a bad call target:"; cat "$GAME/missing_entries.txt"; break; }
  tr -d '\r' < "$GAME/missing_entries.txt" | sort -u | while read -r a; do
    grep -qi "^$a" extra_ee.txt 2>/dev/null || echo "$a"
  done > "$NEW"
  [ -s "$NEW" ] || { echo "already listed, still missing:"; cat "$GAME/missing_entries.txt"; break; }
  tee -a extra_ee.txt < "$NEW"
  sh regen.sh || exit 1
  EXE=build/primal.exe sh build.sh 2>&1 | grep -E "error|built"
done
tail -${TAIL:-8} "$LOG" | cut -c1-200
