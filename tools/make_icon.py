# Draws the integration icon: a football with green "push" signal arcs.
# Writes custom_components/goal_api/brand/icon.png (256 px) and icon@2x.png (512 px), transparent.
# Run: python3 tools/make_icon.py   (needs numpy and Pillow)
import math
import os

import numpy as np
from PIL import Image, ImageDraw

OUT = os.path.join(os.path.dirname(__file__), "..", "custom_components", "goal_api", "brand")
GREEN = (22, 160, 80)
SS = 4  # supersampling


def rot(k, t):
    k = np.asarray(k, float) / np.linalg.norm(k)
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(t) * K + (1 - math.cos(t)) * K @ K


def ball(n):
    """RGBA football, n px, lit from the top left."""
    phi = (1 + 5 ** 0.5) / 2
    ico, dod = [], [(x, y, z) for x in (1, -1) for y in (1, -1) for z in (1, -1)]
    for a in (1, -1):
        for b in (1, -1):
            ico += [(0, a, b * phi), (a, b * phi, 0), (b * phi, 0, a)]
            dod += [(0, a * phi, b / phi), (a / phi, 0, b * phi), (a * phi, b / phi, 0)]
    dirs = np.array(ico + dod, float)
    dirs /= np.linalg.norm(dirs, axis=1, keepdims=True)
    scale = np.ones(32)
    scale[:12] = 2.267 / 2.327
    xs = (np.arange(n) + 0.5) / n * 2 - 1
    u, v = np.meshgrid(xs, xs)
    r2 = u * u + v * v
    inside = r2 <= 1
    p = np.stack([u, -v, np.sqrt(np.clip(1 - r2, 0, 1))], -1)
    R = rot((1, 0.2, 0), -0.55) @ rot((0, 1, 0), 0.35)
    d = (p @ R @ dirs.T) * scale
    part = np.partition(d, -2, axis=-1)
    patch = d.argmax(-1) < 12
    seam = (part[..., -1] - part[..., -2]) < 0.012
    L = np.array([-0.5, 0.6, 0.65])
    L /= np.linalg.norm(L)
    lam = np.clip(p @ L, 0, 1)
    H = L + np.array([0, 0, 1.0])
    H /= np.linalg.norm(H)
    spec = np.clip(p @ H, 0, 1) ** 40 * 0.55
    b = lam * 0.62 + 0.38
    col = np.where(patch[..., None], np.array([24, 28, 30.0]), np.array([248, 248, 244.0])) * b[..., None]
    col = np.where((seam & ~patch)[..., None], np.array([90, 94, 96.0]) * b[..., None], col)
    col = col + spec[..., None] * 255
    img = np.zeros((n, n, 4), np.uint8)
    img[..., :3] = np.clip(col, 0, 255).astype(np.uint8)
    img[..., 3] = np.where(inside, 255, 0)
    return Image.fromarray(img, "RGBA")


def icon(size):
    n = size * SS
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # signal arcs around the top-right of the ball
    cx, cy = 0.37 * n, 0.63 * n
    for i, (r, w) in enumerate(((0.44, 0.068), (0.565, 0.068))):
        rr = r * n
        d.arc([cx - rr, cy - rr, cx + rr, cy + rr], 282, 348, fill=GREEN + (255,), width=int(w * n))
    # ball with a thin dark outline so it reads on light and dark themes
    br = 0.335 * n
    d.ellipse([cx - br - 0.012 * n, cy - br - 0.012 * n, cx + br + 0.012 * n, cy + br + 0.012 * n], fill=(30, 36, 34, 255))
    b = ball(int(2 * br))
    im.alpha_composite(b, (int(cx - br), int(cy - br)))
    im = im.resize((size, size), Image.LANCZOS)
    return im


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    icon(256).save(os.path.join(OUT, "icon.png"))
    icon(512).save(os.path.join(OUT, "icon@2x.png"))
    print("written to", os.path.abspath(OUT))
