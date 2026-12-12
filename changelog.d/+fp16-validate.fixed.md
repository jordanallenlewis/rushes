Converted fp16 BiRefNet models are checked by loading them before they are cached; a conversion onnxruntime cannot load is retried with a second converter, and falls back to fp32 with a warning.
