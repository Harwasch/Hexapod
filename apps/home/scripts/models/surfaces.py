# The first three quarters of the atlas are free for prints and custom finishes.
finishes = {
    # sRGB, roughness, metal, finish
    "chrome": ("d6dcdf", 0.13, 1, "polish"),
    "steel": ("b1b6bb", 0.32, 1, "brush"),
    "alloy": ("676e75", 0.34, 0.88, "brush"),
    "black": ("25292d", 0.32, 0.68, "brush"),
    "rubber": ("1a1c20", 0.69, 0, "grain"),
    "void": ("06080a", 0.8, 0, ""),
    "shell": ("c7c8c6", 0.4, 0, "grain"),
    "carbon": ("34393e", 0.48, 0.08, "grain"),
    "glass": ("0b121a", 0.115, 0.18, "polish"),
    "optic": ("122d44", 0.085, 0.42, "polish"),
    "brass": ("e8b36a", 0.28, 1, "brush"),
    "copper": ("cd723e", 0.29, 0.92, "brush"),
    "red": ("cf341d", 0.3, 0, ""),
    "amber": ("e89137", 0.35, 0.16, ""),
    "light": ("9ae4d6", 0.24, 0, ""),
    "white": ("e8e9e5", 0.43, 0, ""),
}
patches = {
    name: (i % 8 * 128, 768 + i // 8 * 128, 128, 128) for i, name in enumerate(finishes)
}
patches.update(print=(0, 0, 768, 768), label=(768, 0, 256, 256))

# Reserve solid patches for the moulded parts. UV at the centre keeps
# adjacent finishes out of narrow faces even on the smallest mip levels.
patches["satin"] = (768, 256, 128, 128)
patches["coat"] = (768, 384, 256, 128)
patches["guard"] = (768, 512, 128, 128)
patches["trim"] = (896, 512, 128, 128)
patches["boot"] = (768, 640, 128, 128)
patches["flange"] = (896, 640, 128, 128)
