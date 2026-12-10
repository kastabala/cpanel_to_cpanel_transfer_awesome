"""Loopback SOCKS5 proxy for one SSH destination over a selected macOS route."""

import argparse
import asyncio
import ipaddress
import socket
import struct


IP_BOUND_IF = 25  # Darwin's netinet/in.h


async def relay(reader, writer):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    writer.write_eof()


async def open_tunnel(reader, writer, destination, interface):
    version, methods = await reader.readexactly(2)
    if version != 5:
        return
    if 0 not in await reader.readexactly(methods):
        writer.write(b"\x05\xff")
        await writer.drain()
        return
    writer.write(b"\x05\x00")
    await writer.drain()
    response = b"\x05%s\x00\x01\x00\x00\x00\x00\x00\x00"
    if await reader.readexactly(4) != b"\x05\x01\x00\x01":
        writer.write(response % b"\x08")
        await writer.drain()
        return
    address = socket.inet_ntoa(await reader.readexactly(4))
    port, = struct.unpack("!H", await reader.readexactly(2))
    if (address, port) != destination:
        writer.write(response % b"\x02")
        await writer.drain()
        return
    outgoing = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    upstream = None
    try:
        if interface is not None:
            outgoing.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF, interface)
        outgoing.setblocking(False)
        await asyncio.wait_for(asyncio.get_running_loop().sock_connect(outgoing, destination), timeout=8)
        upstream = await asyncio.open_connection(sock=outgoing)
        writer.write(response % b"\x00")
        await writer.drain()
    except OSError as error:
        if upstream:
            upstream[1].close()
        else:
            outgoing.close()
        # Reply before the SOCKS client's own timeout, which would mask the failed destination.
        writer.write(response % (b"\x05" if isinstance(error, ConnectionRefusedError) else b"\x04"))
        await writer.drain()
        return
    except BaseException:
        if upstream:
            upstream[1].close()
        else:
            outgoing.close()
        raise
    return upstream


async def serve(destination, interface, port):
    async def handle(reader, writer):
        upstream = None
        try:
            upstream = await asyncio.wait_for(open_tunnel(reader, writer, destination, interface), timeout=15)
            if upstream:
                async with asyncio.TaskGroup() as tasks:
                    tasks.create_task(relay(reader, upstream[1]))
                    tasks.create_task(relay(upstream[0], writer))
        except (OSError, TimeoutError, asyncio.IncompleteReadError, ExceptionGroup):
            pass
        finally:
            if upstream:
                upstream[1].close()
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", port)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-ip", type=ipaddress.IPv4Address, required=True)
    parser.add_argument("--interface", required=True, help='macOS interface name, or "default" for the system route')
    parser.add_argument("--port", type=int, default=11080)
    args = parser.parse_args()
    interface = None if args.interface == "default" else socket.if_nametoindex(args.interface)
    asyncio.run(serve((str(args.source_ip), 22), interface, args.port))
