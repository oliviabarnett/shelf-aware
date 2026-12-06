"""Recreate the illustrated, openly distributable sample clips with OpenCV."""

from pathlib import Path

import cv2
import numpy as np


HERE = Path(__file__).parent
SIZE = (720, 400)


def polygon(image, points, color):
    cv2.fillPoly(image, [np.array(points, dtype=np.int32)], color, cv2.LINE_AA)


def background():
    image = np.full((SIZE[1], SIZE[0], 3), (207, 218, 227), dtype=np.uint8)
    cv2.rectangle(image, (360, 0), (720, 320), (158, 181, 168), -1)
    cv2.rectangle(image, (366, 15), (711, 305), (205, 221, 207), -1)
    cv2.line(image, (366, 92), (711, 92), (168, 186, 172), 4)
    cv2.rectangle(image, (0, 320), (720, 400), (159, 188, 204), -1)
    return image


def carton(image, x, hidden):
    cv2.rectangle(image, (x - 64, 146), (x + 64, 302), (57, 95, 119), -1)
    cv2.rectangle(image, (x - 60, 147), (x + 60, 298), (233, 199, 129), -1)
    polygon(image, [(x - 64, 146), (x - 37, 111), (x + 46, 111), (x + 64, 146)], (218, 206, 175))
    cv2.rectangle(image, (x - 38, 103), (x + 46, 114), (122, 117, 93), -1)
    if not hidden:
        cv2.rectangle(image, (x - 60, 170), (x + 60, 226), (249, 250, 250), -1)
        cv2.putText(image, "MILK", (x - 51, 211), cv2.FONT_HERSHEY_DUPLEX, 1.25, (36, 43, 40), 2, cv2.LINE_AA)


def hand(image, x):
    # A side-on palm and fingers, with the sleeve moving through the same field.
    cv2.rectangle(image, (x - 140, 259), (x - 42, 291), (111, 99, 68), -1)
    cv2.ellipse(image, (x - 15, 272), (41, 22), -8, 0, 360, (129, 170, 210), -1)
    for i, length in enumerate([31, 41, 37, 26]):
        cv2.line(image, (x + 2, 254 + i * 8), (x + length, 249 + i * 8), (129, 170, 210), 7, cv2.LINE_AA)


def clip(name, direction, subject):
    writer = cv2.VideoWriter(str(HERE / name), cv2.VideoWriter_fourcc(*"mp4v"), 12, SIZE)
    if not writer.isOpened():
        raise RuntimeError("The OpenCV video backend needs an MPEG-4 Part 2 encoder.")
    try:
        positions = [None] * 4 + list(range(75, 650, 26)) + [None] * 4
        for x in positions:
            image = background()
            if x is not None:
                if direction == "out":
                    x = SIZE[0] - x
                if subject != "hand":
                    carton(image, x, hidden=subject == "obscured")
                hand(image, x - 36 if subject != "hand" else x)
            writer.write(image)
    finally:
        writer.release()


if __name__ == "__main__":
    clip("01-carton-in.mp4", "in", "carton")
    clip("02-empty-hand.mp4", "in", "hand")
    clip("03-carton-out.mp4", "out", "carton")
    clip("04-hidden-label.mp4", "in", "obscured")
