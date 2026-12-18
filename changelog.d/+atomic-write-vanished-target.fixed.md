A file write no longer fails when a concurrent range-cache GC deletes the file it is replacing (seen as a rare `FileNotFoundError` while storing a range).
