import pytest

from server.tvlibrary import at_home


@pytest.mark.parametrize("address,home", [("192.168.1.5", True), ("10.0.0.7", True), ("172.20.1.1", True), ("100.101.5.6", False),
                                          ("127.0.0.1", False), ("169.254.3.4", False), ("8.8.8.8", False)])
def test_the_address_a_tv_at_home_can_reach(address, home):
    assert at_home(address) is home
