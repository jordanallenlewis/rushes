import selectors

select = selectors.DefaultSelector.select
def poll(self, timeout=None):
    return select(self, 0.01 if timeout is None else min(timeout, 0.01))
selectors.DefaultSelector.select = poll
