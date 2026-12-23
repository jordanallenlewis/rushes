A `.cube` file in `picture.lut` whose path holds an apostrophe, a colon (a Windows drive letter is one) or a backslash now loads; before, ffmpeg could not open it and the render failed.
