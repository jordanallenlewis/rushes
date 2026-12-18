Background blur (bokeh) now keeps every CPU core busy at 4K: the frames it works on at once are sized from the cores and the free memory instead of a fixed 1 GiB, which left most cores idle.
