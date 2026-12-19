#!/bin/bash
# 원본 C# Dsp로 골든 값을 다시 만든다 (Mono 필요: mono-devel).
set -euo pipefail
cd "$(dirname "$0")"
mcs -nowarn:414 -r:System.Drawing.dll -out:/tmp/soundclock_harness.exe DspExtract.cs Harness.cs
mono /tmp/soundclock_harness.exe > dsp_golden.json
