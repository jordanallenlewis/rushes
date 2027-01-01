# Decoded audio, interface 20

All times are **CPU seconds per minute of edited sound**. The first profile used the Python implementation
before moving the loops. The comparison uses the same inputs with the default Python path and with
`RUSHES_NATIVE=only`. The limit on sample differences is zero.

## Inputs and timing

- Linux x86-64, Python 3.12, NumPy 2.5.5, SciPy 1.18.1, Blood 0.0.28. One run at a time with BLAS and OpenMP
  limited to one thread. Other jobs were active on the machine.
- The interview uses its decoded 48 kHz mono recording, original edit list, measured onset and word timings.
  It has 45.913 seconds of edited audio. The second recording has 63.062 seconds after editing. For that
  recording, use 119 frames at 30000/1001 fps every four seconds and nine 250 ms word intervals spaced
  350 ms apart from 80 ms into each piece. The short input uses its first two seconds. The long input
  repeats the recording four times before cutting, giving 252.160 seconds.
- Time from `splice_pcm` through bed fitting and `finish`, including intermediate WAV files, the three output
  buses and FFmpeg metering. Source decoding, model work and video rendering are outside the interval.
  Use the voice defaults with denoising off, breath reduction 6 dB, speech LRA target 1 and parallel mix
  0.23. A stereo test bed uses standard normal samples scaled by 0.05, seed 20, up to 17 seconds, looped
  and ducked by the chain.
- Main-process timers use processor time. Child time sums system and user time for completed processes.
  Rows include their callees, so they overlap. Component medians need not add to the median total.

## Initial profile

One run per recording. The first column of each pair includes Rushes, NumPy, file handling and other
in-process work outside the timed SciPy calls. The second counts the SciPy calls inside the function.
FFmpeg runs in child processes and appears separately. Including FFmpeg, the first run took 6.1843
CPU seconds per minute on the interview and 7.0915 on the longer speech.

| Function | Interview own | Interview SciPy | Speech own | Speech SciPy |
| --- | ---: | ---: | ---: | ---: |
| `splice_pcm` | 0.0076 | 0.0000 | 0.0064 | 0.0000 |
| `cover_clicks` | 0.0013 | 0.0000 | 0.0013 | 0.0000 |
| `fit` | 0.0552 | 0.0000 | 0.0808 | 0.0000 |
| `quiet` | 0.0342 | 0.0000 | 0.0362 | 0.0000 |
| `outline` | 0.0209 | 0.0000 | 0.0445 | 0.0000 |
| `silent_parts` | 0.0517 | 0.0000 | 0.0552 | 0.0000 |
| `_power` | 0.1048 | 0.0000 | 0.1337 | 0.0000 |
| `_process_voice` | 0.9781 | 1.1945 | 1.3125 | 1.3957 |
| `highpass` | 0.0044 | 0.0179 | 0.0039 | 0.0148 |
| `deplosive` | 0.1180 | 0.0631 | 0.0771 | 0.0454 |
| `breaths` | 0.0820 | 0.0779 | 0.1348 | 0.1149 |
| `expander` | 0.1493 | 0.0406 | 0.2945 | 0.0672 |
| `warmth` | 0.0617 | 0.2285 | 0.1125 | 0.2867 |
| `parallel_compress` | 0.0730 | 0.0087 | 0.1255 | 0.0204 |
| `deesser` | 0.1166 | 0.1020 | 0.2102 | 0.1500 |
| `sibilance_band` | 0.0123 | 0.0404 | 0.0260 | 0.0488 |
| `speech_leveller` | 0.1065 | 0.0512 | 0.1186 | 0.0464 |
| `_rate_limited_gain` | 0.0124 | 0.0000 | 0.0106 | 0.0000 |
| `leveler` | 0.0575 | 0.0094 | 0.0558 | 0.0100 |
| `tone_match` | 0.0113 | 0.0701 | 0.0114 | 0.0642 |
| `boom_match` | 0.0343 | 0.2321 | 0.0154 | 0.1843 |
| `bright_match` | 0.0080 | 0.0941 | 0.0195 | 0.1755 |
| `peak_catcher` | 0.1194 | 0.1135 | 0.1059 | 0.1078 |
| `peak_blocks` | 0.4617 | 0.6055 | 0.4978 | 0.8497 |
| `limit` | 0.1952 | 0.1677 | 0.1869 | 0.2118 |
| `master_limit` | 0.1509 | 0.1669 | 0.1462 | 0.2111 |
| `solve_gain` | 0.5013 | 0.4930 | 0.6185 | 0.7695 |
| `speech_activity` | 0.0015 | 0.0000 | 0.0015 | 0.0000 |
| `music_bed` | 0.1285 | 0.0479 | 0.2020 | 0.0576 |
| `mix_bus` | 0.0243 | 0.0000 | 0.0381 | 0.0000 |
| `rms_env_db` | 0.1247 | 0.1061 | 0.1673 | 0.1466 |
| `mean_square` | 0.0688 | 0.1061 | 0.0978 | 0.1466 |
| `band` | 0.0157 | 0.1570 | 0.0169 | 0.1931 |
| `ctrl` | 0.0767 | 0.0000 | 0.0945 | 0.0000 |
| `ballistics` | 0.0756 | 0.0000 | 0.0861 | 0.0000 |
| `to_samples` | 0.1248 | 0.0000 | 0.1976 | 0.0000 |
| `_gain_curve` | 0.1426 | 0.0000 | 0.2834 | 0.0000 |
| `undb` | 0.1337 | 0.0000 | 0.2015 | 0.0000 |
| `integrated_loudness` | 0.4316 | 0.2994 | 0.5108 | 0.3821 |
| `momentary` | 0.0156 | 0.0146 | 0.0156 | 0.0200 |
| `measure` | 0.3547 | 0.5487 | 0.2740 | 0.6380 |
| `limiter_share` | 0.1588 | 0.0000 | 0.1631 | 0.0000 |
| `_finite` | 0.0222 | 0.0000 | 0.0271 | 0.0000 |
| `finish` | 2.5334 | 2.5517 | 2.9832 | 3.1679 |
| `scipy.butter` | 0.0000 | 0.0039 | 0.0000 | 0.0031 |
| `scipy.sosfilt` | 0.0000 | 0.4141 | 0.0000 | 0.5105 |
| `scipy.sosfiltfilt` | 0.0000 | 0.1540 | 0.0000 | 0.1906 |
| `scipy.welch` | 0.0000 | 1.2497 | 0.0000 | 1.4373 |
| `scipy.resample_poly` | 0.0000 | 0.6223 | 0.0000 | 0.8779 |
| `scipy.uniform_filter1d` | 0.0000 | 0.1066 | 0.0000 | 0.1470 |
| `scipy.minimum_filter1d` | 0.0000 | 0.0011 | 0.0000 | 0.0014 |
| Main process | 2.6169 | 2.5517 | 3.0900 | 3.1679 |
| FFmpeg | 1.0157 | 0.0000 | 0.8336 | 0.0000 |

## Median of five

Each pair is Python / Blood. Order alternated between runs. Each timing includes input preparation, output
allocation and reading the result. All ten runs per size produced the same report and decoded float32
bytes for the edit, voice, effects and mix. The short run is especially sensitive to the cost of starting
FFmpeg. In these runs the master limiter row covers the final master. Trials are counted under
`solve_gain` and `limit`.

| Work | 2 s | Interview | Speech | 252 s |
| --- | ---: | ---: | ---: | ---: |
| **Whole stage** | 12.4173 / 13.4993 | 6.0361 / 5.1561 | 5.8994 / 5.1718 | 6.1360 / 5.3442 |
| Main process | 6.8738 / 6.0557 | 4.9846 / 4.1537 | 4.9997 / 4.2966 | 5.3882 / 4.5629 |
| FFmpeg | 5.5435 / 6.9990 | 0.7481 / 1.0686 | 0.9260 / 0.9670 | 0.7478 / 0.7813 |
| `splice_pcm` | 0.0144 / 0.0149 | 0.0032 / 0.0029 | 0.0039 / 0.0031 | 0.0039 / 0.0027 |
| `fit` | 0.2231 / 0.0820 | 0.0495 / 0.0054 | 0.0366 / 0.0052 | 0.0101 / 0.0012 |
| `finish` | 6.2908 / 5.9264 | 4.8658 / 4.1301 | 4.9414 / 4.2777 | 5.3713 / 4.5462 |
| `_process_voice` | 2.6313 / 2.2552 | 2.3247 / 1.8819 | 2.4360 / 1.9422 | 2.5349 / 1.9916 |
| `highpass` | 0.0418 / 0.0379 | 0.0223 / 0.0214 | 0.0237 / 0.0182 | 0.0211 / 0.0195 |
| `deplosive` | 0.1746 / 0.1123 | 0.1482 / 0.1144 | 0.1989 / 0.0987 | 0.1747 / 0.1001 |
| `breaths` | 0.1119 / 0.1168 | 0.1876 / 0.1032 | 0.2063 / 0.1270 | 0.1391 / 0.1210 |
| `expander` | 0.1026 / 0.0653 | 0.1490 / 0.0709 | 0.1418 / 0.0701 | 0.1246 / 0.0830 |
| `warmth` | 1.2494 / 0.8506 | 0.3800 / 0.2492 | 0.2623 / 0.2814 | 0.3326 / 0.2903 |
| `parallel_compress` | 0.0616 / 0.0414 | 0.1095 / 0.0394 | 0.0917 / 0.0539 | 0.1155 / 0.0777 |
| `deesser` | 0.2110 / 0.1954 | 0.2991 / 0.1488 | 0.3324 / 0.2492 | 0.3091 / 0.2487 |
| `sibilance_band` | 0.0810 / 0.0810 | 0.0743 / 0.0442 | 0.0887 / 0.0651 | 0.0612 / 0.0707 |
| `speech_leveller` | 0.1182 / 0.0911 | 0.1894 / 0.0893 | 0.1589 / 0.1345 | 0.1987 / 0.0980 |
| `leveler` | 0.0580 / 0.0386 | 0.1033 / 0.0317 | 0.0893 / 0.0572 | 0.0803 / 0.0474 |
| `tone_match` | 0.1251 / 0.1515 | 0.0891 / 0.0726 | 0.1225 / 0.1306 | 0.0935 / 0.1130 |
| `boom_match` | 0.1590 / 0.2291 | 0.2388 / 0.1999 | 0.1674 / 0.2291 | 0.2130 / 0.2303 |
| `bright_match` | 0.0766 / 0.0821 | 0.1011 / 0.1624 | 0.0982 / 0.0880 | 0.1078 / 0.1188 |
| `peak_catcher` | 0.2208 / 0.1648 | 0.2555 / 0.1502 | 0.2224 / 0.2572 | 0.2838 / 0.2179 |
| `peak_blocks` | 0.9646 / 1.0918 | 0.9236 / 0.6985 | 0.9038 / 0.6965 | 1.0063 / 0.7839 |
| `limit` | 0.3224 / 0.3551 | 0.3398 / 0.2221 | 0.3108 / 0.2817 | 0.3996 / 0.2624 |
| `master_limit` | 0.2574 / 0.3238 | 0.2718 / 0.1981 | 0.2523 / 0.2265 | 0.3137 / 0.2212 |
| `solve_gain` | 0.7988 / 1.1109 | 0.7591 / 0.7130 | 0.8004 / 0.6126 | 0.9507 / 0.8337 |
| `speech_activity` | 0.0010 / 0.0014 | 0.0015 / 0.0021 | 0.0014 / 0.0015 | 0.0084 / 0.0109 |
| `music_bed` | 0.1643 / 0.1708 | 0.1431 / 0.1346 | 0.1291 / 0.1318 | 0.2348 / 0.1754 |
| `mix_bus` | 0.0157 / 0.0128 | 0.0140 / 0.0135 | 0.0123 / 0.0046 | 0.0251 / 0.0087 |
| `quiet` | 0.0828 / 0.0356 | 0.0268 / 0.0031 | 0.0197 / 0.0033 | 0.0052 / 0.0007 |
| `outline` | 0.0680 / 0.0141 | 0.0218 / 0.0023 | 0.0160 / 0.0018 | 0.0045 / 0.0004 |
| `silent_parts` | 0.1392 / 0.0441 | 0.0502 / 0.0115 | 0.0612 / 0.0139 | 0.0576 / 0.0098 |
| `_power` | 0.2555 / 0.0631 | 0.0950 / 0.0148 | 0.1005 / 0.0186 | 0.0673 / 0.0126 |
| `_levels` | 0.0124 / 0.0071 | 0.0230 / 0.0027 | 0.0340 / 0.0026 | 0.0263 / 0.0028 |
| `_envelope` | 0.0524 / 0.0082 | 0.0481 / 0.0050 | 0.0470 / 0.0055 | 0.0586 / 0.0072 |
| `_split_gain` | 0.0404 / 0.0385 | 0.0554 / 0.0465 | 0.0673 / 0.0543 | 0.0768 / 0.0549 |

### Compiled passes

All 18 passes were faster on both normal recordings. Including FFmpeg, the entire stage took 14.6% less
processor time on the interview and 12.3% less on the longer speech. For the two-second excerpt the main
process took less time, but FFmpeg took enough extra time to make the stage 8.7% slower.

Only the work inside the switch, including packing, summed over all calls in a run. The peak pass starts
after each SciPy resampling call. The split pass applies a band gain. The envelope pass serves parallel
compression and bed ducking. Trial gain without limiting uses the trial pass. With limiting, the gain and
limiter multiply in one pass with an intermediate float32 rounding.

| Work | 2 s | Interview | Speech | 252 s |
| --- | ---: | ---: | ---: | ---: |
| `splice` | 0.0093 / 0.0095 | 0.0028 / 0.0022 | 0.0035 / 0.0025 | 0.0033 / 0.0021 |
| `power` | 0.2506 / 0.0590 | 0.0947 / 0.0145 | 0.1002 / 0.0185 | 0.0672 / 0.0125 |
| `peaks` | 0.2761 / 0.0425 | 0.2994 / 0.0386 | 0.2689 / 0.0510 | 0.3022 / 0.0505 |
| `blocks` | 0.0111 / 0.0058 | 0.0228 / 0.0025 | 0.0339 / 0.0025 | 0.0263 / 0.0028 |
| `deplosive` | 0.0377 / 0.0065 | 0.0474 / 0.0033 | 0.0556 / 0.0032 | 0.0687 / 0.0042 |
| `expander` | 0.0397 / 0.0038 | 0.0537 / 0.0034 | 0.0515 / 0.0027 | 0.0429 / 0.0042 |
| `breaths` | 0.0133 / 0.0035 | 0.0180 / 0.0015 | 0.0190 / 0.0014 | 0.0180 / 0.0026 |
| `deesser` | 0.0286 / 0.0056 | 0.0495 / 0.0037 | 0.0512 / 0.0057 | 0.0649 / 0.0068 |
| `split` | 0.0180 / 0.0121 | 0.0241 / 0.0179 | 0.0290 / 0.0218 | 0.0366 / 0.0199 |
| `ride` | 0.0430 / 0.0083 | 0.0725 / 0.0067 | 0.0484 / 0.0096 | 0.0595 / 0.0078 |
| `leveler` | 0.0265 / 0.0042 | 0.0487 / 0.0025 | 0.0407 / 0.0033 | 0.0387 / 0.0051 |
| `envelope` | 0.0513 / 0.0071 | 0.0480 / 0.0049 | 0.0469 / 0.0054 | 0.0586 / 0.0072 |
| `limiter` | 0.0111 / 0.0008 | 0.0157 / 0.0003 | 0.0104 / 0.0004 | 0.0164 / 0.0002 |
| `interpolate` | 0.0130 / 0.0012 | 0.0125 / 0.0011 | 0.0096 / 0.0018 | 0.0361 / 0.0024 |
| `limit_gain` | 0.0021 / 0.0011 | 0.0041 / 0.0014 | 0.0036 / 0.0026 | 0.0045 / 0.0020 |
| `trial` | 0.0090 / 0.0057 | 0.0071 / 0.0036 | 0.0092 / 0.0040 | 0.0118 / 0.0054 |
| `bed` | 0.0151 / 0.0051 | 0.0179 / 0.0098 | 0.0132 / 0.0026 | 0.0255 / 0.0063 |
| `mix` | 0.0143 / 0.0101 | 0.0139 / 0.0132 | 0.0122 / 0.0045 | 0.0250 / 0.0087 |

### Unchanged dependencies and checks

SciPy's compiled filters, resampling and Welch analysis stay in place. SciPy resamples chunks with
the same 64-sample margins. Python discards the overlap before passing each chunk to Blood. NumPy still supplies logarithms, powers,
trigonometric windows and percentile and energy reductions. Python chooses the samples to protect at a join,
room-tone grains and breath classes. It keeps the gain search between loudness readings, the slope and
loudness checks, and the independent detector used after encoding.

| Work | 2 s | Interview | Speech | 252 s |
| --- | ---: | ---: | ---: | ---: |
| `rms_env_db` | 0.1259 / 0.1126 | 0.2111 / 0.1607 | 0.2784 / 0.2083 | 0.2235 / 0.2278 |
| `mean_square` | 0.0928 / 0.0842 | 0.1535 / 0.1194 | 0.2003 / 0.1526 | 0.1630 / 0.1664 |
| `band` | 0.2507 / 0.2598 | 0.1742 / 0.1653 | 0.2457 / 0.2007 | 0.1788 / 0.1738 |
| `undb` | 0.1051 / 0.1250 | 0.1356 / 0.1187 | 0.1277 / 0.1576 | 0.1697 / 0.1448 |
| `integrated_loudness` | 0.6179 / 0.7804 | 0.5952 / 0.6682 | 0.6296 / 0.6651 | 0.8453 / 0.7319 |
| `momentary` | 0.0424 / 0.0480 | 0.0334 / 0.0351 | 0.0249 / 0.0317 | 0.0453 / 0.0475 |
| `measure` | 0.9250 / 1.0275 | 0.5957 / 0.7348 | 0.8670 / 0.7268 | 0.7113 / 0.8226 |
| `limiter_share` | 0.2113 / 0.2177 | 0.1627 / 0.1635 | 0.1609 / 0.1607 | 0.1764 / 0.1813 |
| `_finite` | 0.0094 / 0.0091 | 0.0170 / 0.0209 | 0.0189 / 0.0182 | 0.0206 / 0.0179 |
| `scipy.sosfilt` | 0.6863 / 0.7224 | 0.4019 / 0.4256 | 0.4140 / 0.4492 | 0.5093 / 0.4601 |
| `scipy.sosfiltfilt` | 0.1884 / 0.1933 | 0.1628 / 0.1519 | 0.2279 / 0.1913 | 0.1679 / 0.1644 |
| `scipy.welch` | 1.6550 / 1.7224 | 1.3870 / 1.2795 | 1.2863 / 1.1313 | 1.2456 / 1.3071 |
| `scipy.resample_poly` | 0.6865 / 1.0242 | 0.6252 / 0.6616 | 0.6216 / 0.6329 | 0.6943 / 0.7059 |
| `scipy.uniform_filter1d` | 0.0724 / 0.0661 | 0.0940 / 0.0767 | 0.1340 / 0.1043 | 0.0970 / 0.0951 |
| `scipy.minimum_filter1d` | 0.0020 / 0.0020 | 0.0010 / 0.0006 | 0.0008 / 0.0012 | 0.0016 / 0.0007 |
| `scipy.butter` | 0.0832 / 0.0760 | 0.0053 / 0.0043 | 0.0040 / 0.0034 | 0.0009 / 0.0009 |

## Scope and verification

The switch is local to sample processing in `stages/audio.py`, `audio/chain.py`, `audio/dsp.py` and
`audio/bedfit.py`. Each crossing processes a complete buffer between dependencies or one oversampled
chunk per channel. No crossing carries JSON. Python still decides the secant steps in `solve_gain`,
using the loudness of each trial. The compiled work in that search is peak reduction and sample gain,
including the limiter. The FFT, EQ and resampling already run in compiled libraries. Replacing them with
different formulas risks moving a threshold. The checks in `audiolab`, QA and the post-encode comparison
remain independent. No model, file decoder, beat tracker, sound pack or picture analysis changed.

The linked scale and stereo mix passes target the float32 buses produced by the chain. A float64 limiter
input still uses the compiled float64 control curve, with the final multiply in NumPy. Additional beds
are added in order in NumPy. The expander takes at most 4,096 blocks of look-ahead. Unsupported sizes,
nonfinite detector levels and negative zero in a maximum reduction are left to Python. A rejected call
discards its outputs. There is no buffer retry for PCM because the output sizes are known before the call.

On both recordings a final `only` run and a `shadow` run matched the benchmark reports and all decoded
bus bytes. All 18 entries in `native.differences` were zero. The peak resident size of the benchmark
process was about 1.18 GiB. Measurements are local to this Linux machine. Timings preceded final input
guards and extraction of the Python reference functions.

### Commands and results

Use the test environment's Python with `PYTHONPATH=src`, the built library and one test process.
The first run of `python -m pytest -q --tb=short --hypothesis-seed=20 tests/test_native_audio.py` ended
with `17 errors in 0.30s` during setup because the default temporary directory was unwritable.
All subsequent runs used a temporary directory in the worktree. A temporary pytest plugin counted
`rushes.native.audio._done` calls by status, without changing their results. The commands below omit the
optional counter (`-p build.count_audio`).

```bash
nice -n 10 bash blood/build.sh
# Kernels before adding the new tests: ok listed=0 picked=87 executed=87 passed=87 failed=0 skipped=0 refused=0
# Final kernels: ok listed=0 picked=95 executed=10 passed=95 failed=0 skipped=0 refused=0 cached=85
# Final engine: ok listed=0 picked=8 executed=0 passed=8 failed=0 skipped=0 refused=0 cached=8
# Both packages: ok: 0 lint findings
export PYTHONPATH=src RUSHES_NATIVE=only RUSHES_NATIVE_LIB="$PWD/blood/dist/librushes_kernels.so"
mkdir -p build
run_audio_tests() {
    nice -n 10 python -m pytest -q --basetemp=build/pytest-audio --tb=short --hypothesis-seed=20 "$@"
}
run_audio_tests tests/test_native_audio.py
# 17 passed in 6.79s before adding the separate trial-rounding test

# With a temporary build changing the expander's high >= threshold to high > threshold
run_audio_tests tests/test_native_audio.py::test_pcm_expansion_holds_at_equality
# 1 failed in 0.11s. Restored >= and checked the source against the saved file.

audio_tests=(
    tests/test_native_audio.py tests/test_audio_chain.py tests/test_audio_leveling.py
    tests/test_audio_nonfinite.py tests/test_audio_joins.py tests/test_music_fit.py
    tests/test_audio_breaths.py tests/test_sound_peaks.py
)
run_audio_tests "${audio_tests[@]}"
# 110 passed, 2 warnings in 106.16s (0:01:46)

checks=(
    tests/test_native.py::test_off_by_default
    tests/test_native.py::test_a_library_that_does_not_load
    tests/test_native.py::test_a_refused_call_is_not_an_answer
    tests/test_native.py::test_shadow_returns_python_and_notes_the_difference
    tests/test_native.py::test_shadow_reports_a_missing_value_or_different_shape
    tests/test_native_exact.py::test_no_key_names_the_exact_functions
    tests/test_declared_reads.py::test_a_planted_signal_in_a_dropped_sentence_reaches_no_audio_output
    tests/test_edges.py::test_head_fade_stops_before_an_early_word
    tests/test_audio_harshness.py::test_catching_peaks_again_must_improve_brightness
    tests/test_audio_warmth.py::test_boom_match_preserves_centred_peak_headroom
)
run_audio_tests tests/test_native_audio.py "${checks[@]}"
# 30 passed in 14.85s
run_audio_tests "${audio_tests[@]}" "${checks[@]}"
# 123 passed, 2 warnings in 114.79s (0:01:54)

nice -n 10 uv run -q --only-group dev ruff format src tests
# 1303 files left unchanged
nice -n 10 uv run -q --only-group dev ruff check src tests
# All checks passed!
nice -n 10 uv run -q --only-group dev ruff format --check src tests
# 1303 files already formatted
nice -n 10 python scripts/docs_check.py
# docs check passed
nice -n 10 bash scripts/scrub_check.sh
# note: gitleaks not installed locally; CI runs it
# scrub check passed (3003 files)
```

The two warnings came from existing join tests with deterministic Hypothesis settings that ignore the
command-line seed. The final run made 6,656 successful calls to the library with zero unexpected refusals.
Four deliberate cases returned status 3, one each for mixed signs of zero in a maximum, a NaN peak,
unequal band lengths and excessive look-ahead. Five more invalid inputs stopped at the adapter, before
calling Blood. Six simulated failures in the loader tests are excluded from the counts. None of the timed
inputs needed a fallback. No compiler or library fault was observed.
