r"""YidCraft wiki icon tool - one window.

Make an icon for public/items from:
  * Your PNG   - any PNG from anywhere on your computer
  * 3D model   - a Blockbench model JSON plus a texture PNG, rendered for you
  * Vanilla    - a Minecraft item/block texture read from your client jar

Needs:  pip install pillow numpy     (numpy is only for the 3D model tab)

Run from the wiki project root:
  python copy-vanilla-icons.py
"""
import os
import io
import json
import math
import zipfile
import difflib
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

try:
    from PIL import Image, ImageDraw, ImageTk
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False
try:
    import numpy as np
    HAVE_NP = True
except ImportError:
    HAVE_NP = False

BASE = "assets/minecraft/textures/"
OUT = os.path.join("public", "items")

ITEM = [
    "iron_ingot", "iron_pickaxe", "iron_sword", "redstone", "diamond", "wheat",
    "water_bucket", "egg", "cooked_cod", "bone", "cocoa_beans", "glass_bottle",
    "iron_chestplate", "iron_leggings", "diamond_helmet", "string", "leather",
    "ink_sac", "feather", "black_dye", "gold_nugget", "gold_ingot",
]
BLOCK = [
    "redstone_block", "diamond_block", "cobblestone", "white_terracotta",
    "black_terracotta", "white_wool", "black_wool", "white_candle",
]
ALSO = {"white_wool": "wool"}      # saved under a second name too

DEFAULT_JAR = os.path.expandvars(r"%APPDATA%\.minecraft\versions\1.21.11\1.21.11.jar")

# palette
BG, CARD, INK, MUTED = "#000000", "#000000", "#ffffff", "#7a756b"
LINE, ACCENT, ACCENT_HI, WARN, ERR = "#000000", "#2f7d4f", "#276a43", "#a8650d", "#b3341f"
PREVIEW = 256


# =====================================================================
# Model renderer (software, orthographic, z-buffered; no OpenGL needed)
# =====================================================================
SHADE = {"up": 1.0, "down": 0.5, "north": 0.8, "south": 0.8, "east": 0.6, "west": 0.6}


def _corners(face, f, t):
    """Face corners in Minecraft order: top-left, bottom-left, bottom-right, top-right."""
    return {
        "up":    [(f[0], t[1], f[2]), (f[0], t[1], t[2]), (t[0], t[1], t[2]), (t[0], t[1], f[2])],
        "down":  [(f[0], f[1], t[2]), (f[0], f[1], f[2]), (t[0], f[1], f[2]), (t[0], f[1], t[2])],
        "north": [(t[0], t[1], f[2]), (t[0], f[1], f[2]), (f[0], f[1], f[2]), (f[0], t[1], f[2])],
        "south": [(f[0], t[1], t[2]), (f[0], f[1], t[2]), (t[0], f[1], t[2]), (t[0], t[1], t[2])],
        "west":  [(f[0], t[1], f[2]), (f[0], f[1], f[2]), (f[0], f[1], t[2]), (f[0], t[1], t[2])],
        "east":  [(t[0], t[1], t[2]), (t[0], f[1], t[2]), (t[0], f[1], f[2]), (t[0], t[1], f[2])],
    }[face]


def _default_uv(face, f, t):
    return {
        "up": [f[0], f[2], t[0], t[2]],
        "down": [f[0], 16 - t[2], t[0], 16 - f[2]],
        "north": [16 - t[0], 16 - t[1], 16 - f[0], 16 - f[1]],
        "south": [f[0], 16 - t[1], t[0], 16 - f[1]],
        "west": [f[2], 16 - t[1], t[2], 16 - f[1]],
        "east": [16 - t[2], 16 - t[1], 16 - f[2], 16 - f[1]],
    }[face]


def _rot_xyz(rx, ry, rz):
    """Matrix Rx @ Ry @ Rz, degrees (three.js Euler 'XYZ')."""
    a, b, c = (math.radians(v) for v in (rx, ry, rz))
    ca, sa, cb, sb, cc, sc = math.cos(a), math.sin(a), math.cos(b), math.sin(b), math.cos(c), math.sin(c)
    return (np.array([[1, 0, 0], [0, ca, -sa], [0, sa, ca]])
            @ np.array([[cb, 0, sb], [0, 1, 0], [-sb, 0, cb]])
            @ np.array([[cc, -sc, 0], [sc, cc, 0], [0, 0, 1]]))


def _rot_axis(axis, angle):
    return {"x": _rot_xyz(angle, 0, 0), "y": _rot_xyz(0, angle, 0), "z": _rot_xyz(0, 0, angle)}[axis]


def render_model(model, tex_img, size=128, rot=None, ss=4):
    """Render a model with ONE texture applied everywhere. Returns (RGBA image, face count)."""
    tex = np.asarray(tex_img.convert("RGBA"))
    th, tw = tex.shape[:2]

    elements = model.get("elements")
    flat = False
    if not elements:
        flat = True
        elements = [{"from": [0, 0, 7.5], "to": [16, 16, 8.5], "faces": {
            "north": {"uv": [16, 0, 0, 16]}, "south": {"uv": [0, 0, 16, 16]}}}]

    gui = (model.get("display") or {}).get("gui")
    if rot is None:
        rot = (gui or {}).get("rotation") or ([0, 0, 0] if flat else [30, 225, 0])
    R = _rot_xyz(*rot)

    faces = []
    for el in elements:
        f, t = el["from"], el["to"]
        for face, d in (el.get("faces") or {}).items():
            pts = np.array(_corners(face, f, t), dtype=float) - 8.0
            if el.get("rotation"):
                r = el["rotation"]
                origin = np.array(r["origin"], dtype=float) - 8.0
                pts = (pts - origin) @ _rot_axis(r["axis"], r["angle"]).T + origin
            uv = d.get("uv") or _default_uv(face, f, t)
            uvs = [(uv[0], uv[1]), (uv[0], uv[3]), (uv[2], uv[3]), (uv[2], uv[1])]
            k = (int(d.get("rotation", 0)) // 90) % 4
            uvs = [uvs[(i + k) % 4] for i in range(4)]
            faces.append((pts @ R.T, np.array(uvs, dtype=float), SHADE[face]))

    if not faces:
        return Image.new("RGBA", (size, size), (0, 0, 0, 0)), 0

    allp = np.concatenate([p for p, _, _ in faces])
    mn, mx = allp[:, :2].min(axis=0), allp[:, :2].max(axis=0)
    centre = (mn + mx) / 2
    half = max(mx[0] - mn[0], mx[1] - mn[1]) / 2 * 1.06 or 8.0

    S = int(size * ss)
    out = np.zeros((S, S, 4), dtype=np.uint8)
    zbuf = np.full((S, S), -1e9)

    for pts, uvs, shade in faces:
        sx = (pts[:, 0] - centre[0]) / half * (S / 2) + S / 2
        sy = S / 2 - (pts[:, 1] - centre[1]) / half * (S / 2)
        z = pts[:, 2]
        ax, ay = sx[3] - sx[0], sy[3] - sy[0]
        bx, by = sx[1] - sx[0], sy[1] - sy[0]
        det = ax * by - ay * bx
        if abs(det) < 1e-6:
            continue
        x0, x1 = max(int(math.floor(sx.min())), 0), min(int(math.ceil(sx.max())), S)
        y0, y1 = max(int(math.floor(sy.min())), 0), min(int(math.ceil(sy.max())), S)
        if x0 >= x1 or y0 >= y1:
            continue
        X, Y = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
        dx, dy = X - sx[0], Y - sy[0]
        s = (dx * by - dy * bx) / det
        t = (ax * dy - ay * dx) / det
        inside = (s >= 0) & (s <= 1) & (t >= 0) & (t <= 1)
        if not inside.any():
            continue
        u = uvs[0, 0] + s * (uvs[3, 0] - uvs[0, 0]) + t * (uvs[1, 0] - uvs[0, 0])
        v = uvs[0, 1] + s * (uvs[3, 1] - uvs[0, 1]) + t * (uvs[1, 1] - uvs[0, 1])
        tx = np.clip(np.floor(u / 16 * tw).astype(int), 0, tw - 1)
        ty = np.clip(np.floor(v / 16 * th).astype(int), 0, th - 1)
        texel = tex[ty, tx]
        zf = z[0] + s * (z[3] - z[0]) + t * (z[1] - z[0])
        zb = zbuf[y0:y1, x0:x1]
        ok = inside & (texel[..., 3] >= 25) & (zf > zb - 1e-4)
        if not ok.any():
            continue
        zb[ok] = zf[ok]
        o = out[y0:y1, x0:x1]
        o[ok, :3] = (texel[..., :3].astype(float) * shade).astype(np.uint8)[ok]
        o[ok, 3] = 255

    img = Image.fromarray(out, "RGBA")
    if ss > 1:
        img = img.resize((size, size), Image.BOX)
    return img, len(faces)


# =====================================================================
# helpers
# =====================================================================
def make_checker(side, cell=16):
    img = Image.new("RGBA", (side, side), "#ffffff")
    d = ImageDraw.Draw(img)
    for y in range(0, side, cell):
        for x in range(0, side, cell):
            if (x // cell + y // cell) % 2:
                d.rectangle([x, y, x + cell - 1, y + cell - 1], fill="#e4e1da")
    return img


def fit_square(img, size):
    """Resize to size x size, keeping proportions, padding with transparency."""
    w, h = img.size
    k = size / max(w, h)
    nw, nh = max(1, round(w * k)), max(1, round(h * k))
    img = img.resize((nw, nh), Image.NEAREST if k >= 1 else Image.BOX)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(img, ((size - nw) // 2, (size - nh) // 2))
    return out


def clean_path(p):
    return os.path.expandvars(p.strip().strip('"').strip("'"))


# =====================================================================
# the one window
# =====================================================================
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("YidCraft wiki icon tool")
        self.configure(bg=BG)
        self.minsize(860, 600)

        self.sources = {}        # tab key -> {"name", "get", "kind", ...}
        self.src = None
        self.photo = None
        self.names = set()       # jar contents
        self.found = {}
        self.vanilla_job = None
        self.model = None
        self.mtex = None
        self.checker = make_checker(PREVIEW)

        self.status_var = tk.StringVar(value="Pick a PNG, a 3D model, or a vanilla item to begin.")
        self.name_var = tk.StringVar()
        self.size_var = tk.StringVar(value="Original")

        self._style()
        self._layout()
        self.load_jar()
        self.name_var.trace_add("write", lambda *_: self.update_exists())
        self.refresh()

    # ---------- styling ----------
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        base = ("Segoe UI", 10)
        s.configure(".", background=BG, foreground=INK, font=base, bordercolor=LINE,
                    lightcolor=BG, darkcolor=BG, troughcolor=LINE, focuscolor=BG)
        s.configure("TFrame", background=BG)
        s.configure("Card.TFrame", background=CARD, relief="solid", borderwidth=1, bordercolor=LINE)
        s.configure("Pane.TFrame", background=CARD)
        s.configure("TLabel", background=BG, foreground=INK)
        s.configure("Pane.TLabel", background=CARD)
        s.configure("Muted.TLabel", background=CARD, foreground=MUTED)
        s.configure("CardMuted.TLabel", background=CARD, foreground=MUTED)
        s.configure("Title.TLabel", font=("Segoe UI Semibold", 17), foreground=INK)
        s.configure("Sub.TLabel", foreground=MUTED)
        s.configure("Status.TLabel", background="#e9e6df", foreground=INK, padding=(20, 8))
        s.configure("TEntry", fieldbackground="#fbfaf7", bordercolor=LINE, padding=5)
        s.configure("TCombobox", fieldbackground="#fbfaf7", bordercolor=LINE, padding=4)
        s.configure("TCheckbutton", background=CARD)
        s.configure("TRadiobutton", background=CARD)
        s.configure("TButton", padding=(12, 6), background="#ece9e1", bordercolor=LINE)
        s.map("TButton", background=[("active", "#e1ddd3")])
        s.configure("Accent.TButton", background=ACCENT, foreground="#ffffff", bordercolor=ACCENT,
                    font=("Segoe UI Semibold", 10), padding=(12, 9))
        s.map("Accent.TButton", background=[("active", ACCENT_HI), ("disabled", "#b9c7bd")],
              foreground=[("disabled", "#eef2ef")])
        s.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
        s.configure("TNotebook.Tab", padding=(18, 8), background="#e4e1da", foreground=MUTED,
                    font=("Segoe UI Semibold", 10), borderwidth=0)
        s.map("TNotebook.Tab", background=[("selected", CARD)], foreground=[("selected", INK)])

    # ---------- layout ----------
    def _layout(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        head = ttk.Frame(self, padding=(24, 18, 24, 10))
        head.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(head, text="Wiki icon tool", style="Title.TLabel").pack(anchor="w")
        ttk.Label(head, text="Make an icon for public/items from your own PNG, a 3D model, or a vanilla texture.",
                  style="Sub.TLabel").pack(anchor="w")

        self.nb = ttk.Notebook(self)
        self.nb.grid(row=1, column=0, sticky="nsew", padx=(24, 12), pady=(0, 12))
        self.tab_png = self._tab("Your PNG")
        self.tab_model = self._tab("3D model")
        self.tab_van = self._tab("Vanilla")
        self.tab_keys = ["png", "model", "vanilla"]
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self.tab_changed())

        self._build_png()
        self._build_model()
        self._build_vanilla()
        self._build_side()

        ttk.Label(self, textvariable=self.status_var, style="Status.TLabel", anchor="w").grid(
            row=2, column=0, columnspan=2, sticky="ew")

    def _tab(self, text):
        f = ttk.Frame(self.nb, style="Pane.TFrame", padding=20)
        f.columnconfigure(1, weight=1)
        self.nb.add(f, text=text)
        return f

    def _path_row(self, parent, row, label, var, command):
        ttk.Label(parent, text=label, style="Pane.TLabel").grid(row=row, column=0, sticky="w", pady=6, padx=(0, 10))
        e = ttk.Entry(parent, textvariable=var)
        e.grid(row=row, column=1, sticky="ew", pady=6)
        ttk.Button(parent, text="Browse...", command=command).grid(row=row, column=2, padx=(8, 0), pady=6)
        return e

    # ---------- right-hand panel ----------
    def _build_side(self):
        side = ttk.Frame(self, style="Card.TFrame", padding=18)
        side.grid(row=1, column=1, sticky="ns", padx=(12, 24), pady=(0, 12))

        self.preview = ttk.Label(side, style="Pane.TLabel")
        self.preview.grid(row=0, column=0, columnspan=2, pady=(0, 14))

        ttk.Label(side, text="Name", style="Pane.TLabel").grid(row=1, column=0, sticky="w")
        row = ttk.Frame(side, style="Pane.TFrame")
        row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(2, 2))
        row.columnconfigure(0, weight=1)
        ttk.Entry(row, textvariable=self.name_var).grid(row=0, column=0, sticky="ew")
        ttk.Label(row, text=".png", style="Muted.TLabel").grid(row=0, column=1, padx=(6, 0))
        self.exists_lbl = ttk.Label(side, text="", style="Muted.TLabel")
        self.exists_lbl.grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 10))

        ttk.Label(side, text="Output size", style="Pane.TLabel").grid(row=4, column=0, sticky="w")
        cb = ttk.Combobox(side, textvariable=self.size_var, state="readonly", width=12,
                          values=["Original", "16", "32", "64", "128", "256", "512"])
        cb.grid(row=4, column=1, sticky="e", pady=(0, 2))
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Label(side, text="3D models use 128 when set to Original.", style="Muted.TLabel").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(0, 14))

        self.save_btn = ttk.Button(side, text="Save to public/items", style="Accent.TButton", command=self.save)
        self.save_btn.grid(row=6, column=0, columnspan=2, sticky="ew")
        ttk.Button(side, text="Open items folder", command=self.open_folder).grid(
            row=7, column=0, columnspan=2, sticky="ew", pady=(8, 0))

    # ---------- tab: your PNG ----------
    def _build_png(self):
        t = self.tab_png
        ttk.Label(t, text="Pick any PNG from anywhere on your computer.\nIt is saved into public/items under the name you choose.",
                  style="Muted.TLabel", justify="left").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        self.png_var = tk.StringVar()
        e = self._path_row(t, 1, "PNG file", self.png_var, self.pick_png)
        e.bind("<Return>", lambda ev: self.load_png(self.png_var.get()))
        self.png_info = ttk.Label(t, text="", style="Muted.TLabel", wraplength=400, justify="left")
        self.png_info.grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 0))

    def pick_png(self):
        p = filedialog.askopenfilename(title="Choose a PNG",
                                       filetypes=[("Images", "*.png *.jpg *.jpeg *.webp"), ("All files", "*.*")])
        if p:
            self.png_var.set(p)
            self.load_png(p)

    def load_png(self, path):
        path = clean_path(path)
        try:
            img = Image.open(path)
            img.load()
            img = img.convert("RGBA")
        except Exception as e:
            self.png_info.config(text=f"Could not open that file: {e}")
            self.say("Could not open that image.", err=True)
            return
        self.png_info.config(text=f"{os.path.basename(path)}  -  {img.width} x {img.height}")
        stem = os.path.splitext(os.path.basename(path))[0]
        self.set_source("png", stem, lambda size=None, i=img: i.copy())
        self.say(f"Loaded {os.path.basename(path)}.")

    # ---------- tab: 3D model ----------
    def _build_model(self):
        t = self.tab_model
        if not HAVE_NP:
            ttk.Label(t, text="The 3D model tab needs numpy.\n\nRun   pip install numpy   then start the tool again.",
                      style="Muted.TLabel", justify="left").grid(row=0, column=0, sticky="w")
            return
        ttk.Label(t, text="Load a Blockbench model JSON and the texture to put on it.\nThe texture you pick is used everywhere; the paths inside the JSON are ignored.",
                  style="Muted.TLabel", justify="left").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        self.json_var, self.mtex_var = tk.StringVar(), tk.StringVar()
        self._path_row(t, 1, "Model JSON", self.json_var, self.pick_json)
        self._path_row(t, 2, "Texture", self.mtex_var, self.pick_mtex)

        self.gui_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(t, text="Use the model's own inventory angle (display.gui)", variable=self.gui_var,
                        command=self.refresh).grid(row=3, column=0, columnspan=3, sticky="w", pady=(12, 4))
        ang = ttk.Frame(t, style="Pane.TFrame")
        ang.grid(row=4, column=0, columnspan=3, sticky="w")
        self.rx, self.ry = tk.StringVar(value="30"), tk.StringVar(value="225")
        ttk.Label(ang, text="Rotate X", style="Pane.TLabel").pack(side="left")
        ex = ttk.Entry(ang, textvariable=self.rx, width=6)
        ex.pack(side="left", padx=(6, 16))
        ttk.Label(ang, text="Rotate Y", style="Pane.TLabel").pack(side="left")
        ey = ttk.Entry(ang, textvariable=self.ry, width=6)
        ey.pack(side="left", padx=(6, 16))
        ttk.Button(ang, text="Render", command=self.refresh).pack(side="left")
        for w in (ex, ey):
            w.bind("<Return>", lambda ev: self.refresh())
        ttk.Label(t, text="Untick the box above to use your own X and Y angles.", style="Muted.TLabel").grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))

    def pick_json(self):
        p = filedialog.askopenfilename(title="Choose the model JSON",
                                       filetypes=[("Model JSON", "*.json"), ("All files", "*.*")])
        if not p:
            return
        self.json_var.set(p)
        guess = os.path.splitext(p)[0] + ".png"           # same-named PNG next to it
        if not self.mtex_var.get() and os.path.exists(guess):
            self.mtex_var.set(guess)
        self.load_model()

    def pick_mtex(self):
        p = filedialog.askopenfilename(title="Choose the texture",
                                       filetypes=[("Images", "*.png *.jpg *.jpeg"), ("All files", "*.*")])
        if p:
            self.mtex_var.set(p)
            self.load_model()

    def load_model(self):
        jp, tp = clean_path(self.json_var.get()), clean_path(self.mtex_var.get())
        if not jp or not tp:
            self.say("Now pick the " + ("texture." if jp else "model JSON."))
            return
        try:
            with open(jp, encoding="utf-8") as f:
                self.model = json.load(f)
        except Exception as e:
            self.say(f"Could not read the JSON: {e}", err=True)
            return
        try:
            self.mtex = Image.open(tp)
            self.mtex.load()
        except Exception as e:
            self.say(f"Could not read the texture: {e}", err=True)
            return

        def get(size=128):
            rot = None if self.gui_var.get() else (float(self.rx.get() or 0), float(self.ry.get() or 0), 0)
            img, n = render_model(self.model, self.mtex, size=size, rot=rot)
            if n == 0:
                raise ValueError("the model has no faces to draw")
            return img

        self.set_source("model", os.path.splitext(os.path.basename(jp))[0], get)

    # ---------- tab: vanilla ----------
    def _build_vanilla(self):
        t = self.tab_van
        self.jar_var = tk.StringVar(value=DEFAULT_JAR)
        self.id_var = tk.StringVar()
        self.kind_var = tk.StringVar(value="item")
        self._path_row(t, 0, "Minecraft jar", self.jar_var, self.browse_jar)
        ttk.Label(t, text="Item or block id", style="Pane.TLabel").grid(row=1, column=0, sticky="w", pady=6, padx=(0, 10))
        e = ttk.Entry(t, textvariable=self.id_var)
        e.grid(row=1, column=1, sticky="ew", pady=6)
        e.bind("<Return>", lambda ev: self.vanilla_check())
        ttk.Button(t, text="Find", command=self.vanilla_check).grid(row=1, column=2, padx=(8, 0), pady=6)
        self.id_var.trace_add("write", lambda *_: self._debounce_vanilla())

        self.kind_frame = ttk.Frame(t, style="Pane.TFrame")
        self.kind_frame.grid(row=2, column=1, sticky="w")
        self.van_info = ttk.Label(t, text="Type an exact id such as gold_ingot or redstone_block.",
                                  style="Muted.TLabel", wraplength=420, justify="left")
        self.van_info.grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 14))

        ttk.Separator(t).grid(row=4, column=0, columnspan=3, sticky="ew", pady=6)
        ttk.Button(t, text="Add the standard list", command=self.add_standard).grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Label(t, text=f"Copies {len(ITEM) + len(BLOCK)} common icons straight into public/items.",
                  style="Muted.TLabel").grid(row=6, column=0, columnspan=3, sticky="w", pady=(4, 0))

    def browse_jar(self):
        p = filedialog.askopenfilename(
            title="Choose the Minecraft client jar", filetypes=[("Jar files", "*.jar"), ("All files", "*.*")],
            initialdir=os.path.dirname(clean_path(self.jar_var.get())) or None)
        if p:
            self.jar_var.set(p)
            self.load_jar()

    def load_jar(self):
        try:
            with zipfile.ZipFile(clean_path(self.jar_var.get())) as z:
                self.names = set(z.namelist())
            self.van_info.config(text=f"Jar loaded ({len(self.names)} files). Type an exact id.")
        except Exception as e:
            self.names = set()
            self.van_info.config(text=f"Could not open the jar: {e}")

    def read_jar(self, path):
        with zipfile.ZipFile(clean_path(self.jar_var.get())) as z:
            return z.read(path)

    def _debounce_vanilla(self):
        if self.vanilla_job:
            self.after_cancel(self.vanilla_job)
        self.vanilla_job = self.after(350, self.vanilla_check)

    def vanilla_id(self):
        s = self.id_var.get().strip().lower().replace(" ", "_")
        return s[len("minecraft:"):] if s.startswith("minecraft:") else s

    def vanilla_check(self):
        self.vanilla_job = None
        if not self.names:
            self.load_jar()
            if not self.names:
                return
        n = self.vanilla_id()
        for w in self.kind_frame.winfo_children():
            w.destroy()
        self.found = {}
        if not n:
            self.sources.pop("vanilla", None)
            self.tab_changed()
            return
        for kind in ("item", "block"):
            if f"{BASE}{kind}/{n}.png" in self.names:
                self.found[kind] = f"{BASE}{kind}/{n}.png"
        if not self.found:
            pool = sorted({os.path.basename(x)[:-4] for x in self.names
                           if x.startswith((BASE + "item/", BASE + "block/")) and x.endswith(".png")})
            close = difflib.get_close_matches(n, pool, n=6, cutoff=0.6)
            self.van_info.config(text=f'"{n}" was not found.' + ("\nDid you mean: " + ", ".join(close) if close else ""))
            self.sources.pop("vanilla", None)
            self.tab_changed()
            return
        for kind in self.found:
            ttk.Radiobutton(self.kind_frame, text=kind, value=kind, variable=self.kind_var,
                            command=self.vanilla_select).pack(side="left", padx=(0, 12))
        self.kind_var.set("item" if "item" in self.found else "block")
        self.van_info.config(text=f'Found "{n}" as {" and ".join(self.found)}.')
        self.vanilla_select()

    def vanilla_select(self):
        n, path = self.vanilla_id(), self.found.get(self.kind_var.get())
        if not path:
            return
        img = Image.open(io.BytesIO(self.read_jar(path))).convert("RGBA")
        if img.height > img.width:                       # animated texture: first frame
            img = img.crop((0, 0, img.width, img.width))
        self.set_source("vanilla", n, lambda size=None, i=img: i.copy(), alias=ALSO.get(n))

    def add_standard(self):
        if not self.names:
            self.load_jar()
        done, missing = 0, []
        os.makedirs(OUT, exist_ok=True)
        for kind, ids in (("item", ITEM), ("block", BLOCK)):
            for n in ids:
                path = f"{BASE}{kind}/{n}.png"
                if path not in self.names:
                    missing.append(f"{kind}/{n}")
                    continue
                data = self.read_jar(path)
                for dest in {n, ALSO.get(n)}:
                    if dest:
                        with open(os.path.join(OUT, dest + ".png"), "wb") as f:
                            f.write(data)
                done += 1
        msg = f"Copied {done} icons to {os.path.abspath(OUT)}."
        if missing:
            msg += "\n\nNot found in the jar:\n" + "\n".join(missing)
        messagebox.showinfo("Standard list", msg)
        self.say(f"Copied {done} standard icons.")

    # ---------- shared: source, preview, save ----------
    def current_key(self):
        return self.tab_keys[self.nb.index(self.nb.select())]

    def set_source(self, kind, name, get, alias=None):
        self.sources[kind] = {"kind": kind, "name": name, "get": get, "alias": alias}
        self.src = self.sources[kind]
        self.name_var.set(name)
        self.refresh()

    def tab_changed(self):
        self.src = self.sources.get(self.current_key())
        if self.src:
            self.name_var.set(self.src["name"])
        else:
            self.name_var.set("")
        self.refresh()

    def build(self, preview=False):
        if not self.src:
            return None
        choice = self.size_var.get()
        if self.src["kind"] == "model":
            size = 128 if choice == "Original" else int(choice)
            return self.src["get"](min(size, PREVIEW) if preview else size)
        img = self.src["get"]()
        return img if choice == "Original" else fit_square(img, int(choice))

    def refresh(self):
        img, err = None, None
        try:
            img = self.build(preview=True)
        except Exception as e:
            err = str(e)
        shown = self.checker.copy()
        if img is not None:
            w, h = img.size
            k = PREVIEW / max(w, h)
            if k >= 1:
                z = max(1, int(k))
                small = img.resize((w * z, h * z), Image.NEAREST)
            else:
                small = img.resize((max(1, round(w * k)), max(1, round(h * k))), Image.LANCZOS)
            shown.alpha_composite(small, ((PREVIEW - small.width) // 2, (PREVIEW - small.height) // 2))
        self.photo = ImageTk.PhotoImage(shown)
        self.preview.config(image=self.photo)
        self.save_btn.state(["!disabled"] if img is not None else ["disabled"])
        if err:
            self.say(f"Could not render: {err}", err=True)
        elif img is not None:
            self.say(f"Ready: {img.width} x {img.height}. Check the name, then save.")
        self.update_exists()

    def clean_name(self):
        n = self.name_var.get().strip().lower().replace(" ", "_")
        n = "".join(c for c in n if c.isalnum() or c in "_-.")
        return n[:-4] if n.endswith(".png") else n

    def update_exists(self):
        n = self.clean_name()
        if not n:
            self.exists_lbl.config(text="", foreground=MUTED)
        elif os.path.exists(os.path.join(OUT, n + ".png")):
            self.exists_lbl.config(text="Already exists - saving replaces it.", foreground=WARN)
        else:
            self.exists_lbl.config(text="New file.", foreground=MUTED)

    def save(self):
        name = self.clean_name()
        if not name:
            self.say("Give the icon a name first.", err=True)
            return
        try:
            img = self.build()
        except Exception as e:
            self.say(f"Could not render: {e}", err=True)
            return
        if img is None:
            return
        path = os.path.join(OUT, name + ".png")
        if os.path.exists(path) and not messagebox.askyesno("Replace file?", f"{name}.png already exists. Replace it?"):
            return
        os.makedirs(OUT, exist_ok=True)
        img.save(path)
        extra = ""
        alias = self.src.get("alias") if self.src else None
        if alias and name == self.src["name"]:
            img.save(os.path.join(OUT, alias + ".png"))
            extra = f" (and {alias}.png)"
        self.say(f"Saved {os.path.abspath(path)}{extra}")
        self.update_exists()

    def open_folder(self):
        os.makedirs(OUT, exist_ok=True)
        try:
            if hasattr(os, "startfile"):
                os.startfile(os.path.abspath(OUT))
            else:
                import subprocess
                subprocess.Popen(["xdg-open", os.path.abspath(OUT)])
        except Exception as e:
            self.say(f"Could not open the folder: {e}", err=True)

    def say(self, text, err=False):
        self.status_var.set(text)


if __name__ == "__main__":
    if not HAVE_PIL:
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror("Pillow needed", "This tool needs Pillow.\n\nRun:\n    pip install pillow numpy\n\nthen start it again.")
    else:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)     # crisp text on Windows
        except Exception:
            pass
        App().mainloop()