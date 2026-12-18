Skin's per-frame filters on an AMD GPU (ROCm) no longer go through MIOpen, which searched for a new algorithm for every face-box shape. They run about 50x faster there.
