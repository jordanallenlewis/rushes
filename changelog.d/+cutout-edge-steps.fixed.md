The camera cut-out's edge raise no longer draws motion-blurred fingertips as flat, block-edged patches: the raise is
one smooth remap of the matte, so a fast hand keeps its blur with no hard alpha steps (#301), and the new
`cutout_edge_steps` QA gate fails if a drawn cut-out adds such steps again.
