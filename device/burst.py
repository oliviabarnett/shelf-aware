"""Streaming JPEG burst format shared by the camera senders and relay."""

import binascii


class CaptureSizeError(ValueError):
    pass


def write_capture(stream, captured_at, inside, frames, limit=2 * 1024 * 1024):
    header = '{"version":1,"captured_at":"%s","inside":"%s","frames":[' % (captured_at, inside)
    stream.write(header.encode("ascii"))
    count = 0
    for frame in frames:
        # The camera owns its framebuffer. Encode this frame before requesting another.
        if len(frame) < 5 or bytes(frame[:3]) != b"\xff\xd8\xff" or bytes(frame[-2:]) != b"\xff\xd9":
            raise ValueError("Camera returned an incomplete JPEG")
        size = 4 * ((len(frame) + 2) // 3)
        if size > 256 * 1024 or stream.tell() + size + 5 > limit:
            break
        stream.write(b',"' if count else b'"')
        view = memoryview(frame)
        for pos in range(0, len(frame), 3072):
            stream.write(binascii.b2a_base64(view[pos:pos + 3072]).strip())
        stream.write(b'"')
        count += 1
        if count == 30:
            break
    if count < 3:
        raise CaptureSizeError("Too few frames fit in the capture buffer")
    stream.write(b"]}")
    return count
