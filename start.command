#!/bin/zsh
# Start the local app from Finder. No package installation or network setup.
set -eu
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
umask 077
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,12) else "ReviewHub 需要 Python 3.12 或以上版本")'
exec python3 -m reviewhub start
