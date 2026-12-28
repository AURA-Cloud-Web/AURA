"""Looks at the first bytes of an upload, because a name and a type are only what the sender says."""


def is_audio(start: bytes) -> bool:
    return (
        start.startswith((b"\x1a\x45\xdf\xa3", b"OggS", b"fLaC", b"ID3"))   # WebM, Ogg, FLAC, MP3 with tags
        or (start[:4] == b"RIFF" and start[8:12] == b"WAVE")
        or start[4:8] == b"ftyp"                                             # MP4, which Safari records
        or (len(start) > 1 and start[0] == 0xFF and start[1] & 0xE0 == 0xE0)  # MP3 or AAC frames
    )


def is_image(start: bytes) -> bool:
    return (
        start.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a"))
        or (start[:4] == b"RIFF" and start[8:12] == b"WEBP")
    )
