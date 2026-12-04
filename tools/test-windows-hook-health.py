#!/usr/bin/env python3
"""Run production Windows hook lifecycle against fake Win32 calls using .NET 8.

This portable test does not claim Windows desktop or physical Ctrl coverage.
Supply an existing dotnet runtime, Roslyn csc.dll and .NET runtime directory.
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--dotnet', required=True)
parser.add_argument('--compiler', required=True)
parser.add_argument('--runtime-directory', type=Path, required=True)
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='crossgestures-hook-health-') as temporary:
    output = Path(temporary) / 'WindowsHookHealthSmoke.dll'
    sources = [root / 'WGestures.Core/Impl/Windows/MouseHook.cs',
               root / 'tools/WindowsHookHealthSmoke.cs']
    subprocess.run([args.dotnet, args.compiler, '/nologo', '/nostdlib+', '/target:exe',
                    '/out:' + str(output)] +
                   ['/reference:' + str(path) for path in args.runtime_directory.glob('*.dll')] +
                   [str(path) for path in sources], check=True)
    output.with_suffix('.runtimeconfig.json').write_text(json.dumps({'runtimeOptions': {
        'tfm': 'net8.0', 'framework': {'name': 'Microsoft.NETCore.App', 'version': '8.0.0'},
        'rollForward': 'LatestMinor'}}))
    subprocess.run([args.dotnet, str(output)], check=True)
