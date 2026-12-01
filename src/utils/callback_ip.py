"""Socket identity only; Uvicorn proxy rewriting must be disabled."""

from ipaddress import (
    IPv4Address,
    IPv4Network,
    IPv6Address,
    IPv6Network,
    ip_address,
    ip_network,
)

from starlette.requests import Request

Address = IPv4Address | IPv6Address
Network = IPv4Network | IPv6Network


def address(value: str) -> Address:
    if "%" in value:
        raise ValueError("Invalid peer")
    parsed = ip_address(value)
    if isinstance(parsed, IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped
    return parsed


def networks(value: str) -> tuple[Network, ...]:
    if not value.strip():
        return ()
    try:
        result = tuple(
            ip_network(item.strip(), strict=True) for item in value.split(",")
        )
        if any(item.prefixlen == 0 for item in result):
            raise ValueError
        if any(
            isinstance(item, IPv6Network) and item.network_address.ipv4_mapped
            for item in result
        ):
            raise ValueError
        return result
    except ValueError:
        raise ValueError("Invalid callback network configuration") from None


def contains(peer: Address, allowed: tuple[Network, ...]) -> bool:
    return any(peer in network for network in allowed)


def resolve_peer(request: Request, trusted: tuple[Network, ...]) -> Address:
    if request.client is None:
        raise ValueError("Missing peer")
    peer = address(request.client.host)
    if not contains(peer, trusted):
        return peer  # Untrusted forwarding data is never authoritative.
    # Only XFF is supported. Conflicting families/duplicate headers are ambiguous.
    if request.headers.getlist("forwarded") or request.headers.getlist("x-real-ip"):
        raise ValueError("Ambiguous peer")
    values = request.headers.getlist("x-forwarded-for")
    if not values:
        return peer
    if len(values) != 1:
        raise ValueError("Ambiguous peer")
    chain = [address(item.strip()) for item in values[0].split(",")]
    for hop in reversed(chain):
        if not contains(hop, trusted):
            return hop
    raise ValueError("Ambiguous peer")
