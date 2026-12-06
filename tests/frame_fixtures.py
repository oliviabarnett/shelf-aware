import cv2
import numpy as np


def label_frames(positions=(80, 240, 400), label="MILK"):
    """Yield a blank frame followed by a text label at each requested position."""
    background = np.full((140, 480, 3), 215, dtype=np.uint8)
    yield background
    for x in positions:
        frame = background.copy()
        cv2.rectangle(frame, (x - 64, 40), (x + 64, 100), (255, 255, 255), -1)
        if label:
            cv2.putText(frame, label, (x - 46, 84), cv2.FONT_HERSHEY_DUPLEX, 1.2, (0, 0, 0), 2, cv2.LINE_AA)
        yield frame
