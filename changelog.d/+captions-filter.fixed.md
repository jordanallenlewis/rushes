When FFmpeg lacks libass, a full run checks for words before burning captions. It checks a supplied transcript early only if the selected engine uses it. Otherwise it waits for transcription.
