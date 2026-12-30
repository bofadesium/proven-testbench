#!/bin/sh
# Puts AnTT, the proof checker of Anthropic's Rattle language, in tools/antt.
#
#   ./get_antt.sh               downloads Rattle's source code and builds AnTT, in about 5 minutes on 4 cores
#   ./get_antt.sh ~/rattle      uses a copy of Rattle that you already have, and builds AnTT only if it isn't there yet
#
# To build, it needs git and Rust (https://rustup.rs).
set -eu
tested=3237c1496bb7566637d2bacf51c67d8c984d4e56
here=$(cd "$(dirname "$0")" && pwd)

if [ $# -eq 0 ] && ! command -v cargo >/dev/null; then
    echo "There is no cargo here. Install Rust from https://rustup.rs, run . \"\$HOME/.cargo/env\" and then this again." >&2
    exit 1
fi

if [ $# -gt 0 ]; then
    rattle=$(git -C "$1" rev-parse --show-toplevel 2>/dev/null || (cd "$1" && pwd))
    commit=$(git -C "$rattle" rev-parse HEAD 2>/dev/null || echo unknown)
    [ "$commit" = "$tested" ] || echo "Note: this agent was tested with Rattle at commit $tested, and yours is $commit."
else
    rattle=$here/tools/rattle
    [ -d "$rattle" ] || git clone --filter=blob:none --no-checkout https://github.com/anthropics/rattle "$rattle"
    git -C "$rattle" checkout --quiet "$tested"
fi
[ -d "$rattle/antt/lib" ] || { echo "$rattle is not a copy of https://github.com/anthropics/rattle" >&2; exit 1; }

# Rattle's own build leaves AnTT in one of the first two folders, and a build of AnTT alone in the last one.
for folder in rattle/build/cargo/x86_64-unknown-linux-musl rattle/build/cargo antt/target; do
    antt=$rattle/$folder/release/antt
    [ ! -x "$antt" ] || break
done
if [ ! -x "$antt" ]; then
    # Rattle's own settings optimize across all of its parts, and then cargo needs 14 to 20 minutes
    (cd "$rattle/antt" && CARGO_PROFILE_RELEASE_LTO=off CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16 cargo build --release -p antt)
fi

rm -rf "$here/tools/antt"
mkdir -p "$here/tools/antt"
cp "$antt" "$here/tools/antt/antt"
cp -rL "$rattle/antt/lib" "$here/tools/antt/lib"  # some of its files are links to other folders of Rattle
"$here/tools/antt/antt" --version
echo "AnTT is in $here/tools/antt"
