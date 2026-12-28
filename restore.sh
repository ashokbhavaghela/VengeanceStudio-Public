#!/bin/sh
set -eu
cd "$(dirname "$0")"
test -f studio.py && test -f vengeance || exit 1
mkdir -p media references assets jobs analysis proxies previews exports out temp backups tools/models integrations
chmod u+x vengeance
./vengeance help
./vengeance skills --need thumbnail
./vengeance doctor
