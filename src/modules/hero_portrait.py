"""Composite transparent hero artwork before applying a tile or circle mask."""


def portrait_backdrop(image):
    from PIL import Image

    # Lanczos can leave bright RGB values in pixels with near-zero alpha.
    # Flatten on the dark portrait background before replacing the alpha channel.
    background = Image.new("RGBA", image.size, (16, 26, 41, 255))
    background.alpha_composite(image.convert("RGBA"))
    return background
