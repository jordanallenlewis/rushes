Skin on ROCm GPUs no longer asks for a multi-GB convolution workspace when it grows the face mask: the grow is about 1000x faster there, and it fits the shared-memory cap.
