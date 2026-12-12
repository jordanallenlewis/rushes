A remote GPU worker now retries a job once in a fresh child when ONNX Runtime transiently drops its requested execution provider, and reports the runtime's provider error when available.
