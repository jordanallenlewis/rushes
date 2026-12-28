import os
def pytest_generate_tests(metafunc):
    metafunc.fixturenames.append("rep")
    metafunc.parametrize("rep", range(int(os.environ["REP"])))
