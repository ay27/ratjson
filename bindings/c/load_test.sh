#!/bin/sh
set -eu
exec "$1" "$(realpath "$2")"
