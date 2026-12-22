A remote worker with PyTorch installed uses its GPU for mattes again: it loads the CUDA files from the NVIDIA wheels when PyTorch does not bring them, instead of dropping to the CPU without a word.
