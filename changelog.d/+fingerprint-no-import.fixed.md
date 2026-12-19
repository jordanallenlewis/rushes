A broken optional library (for example a PyTorch install whose CUDA files do not match) no longer ends every run: working out what to redo reads the source files and no longer loads them.
