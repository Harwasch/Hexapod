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

# Instruments share the same material channels. Only the colour of the optics
# and the markings on each face vary between models.
instruments = {
    "thermal",
    "puck",
    "air",
    "motion",
    "phone",
    "tag",
    "plc",
    "power",
    "vib",
    "any",
    "robot",
    "state",
    "leak",
    "weather",
    "scale",
}
patches.update(
    objective=(0, 0, 512, 512),
    fresnel=(512, 0, 256, 512),
    lcd=(0, 512, 512, 256),
    grille=(512, 512, 256, 256),
    anodised=(896, 256, 128, 128),
)
resins = {
    "satin": ("d7d8d4", 0.38, 0, "powder"),
    "boot": ("25292e", 0.6, 0, "powder"),
    "guard": ("505861", 0.39, 0.47, "powder"),
    "trim": ("31363b", 0.44, 0.22, "powder"),
    "coat": ("aeb4ba", 0.48, 0.20, "powder"),
    "flange": ("858d99", 0.36, 0.64, "powder"),
    "anodised": ("b66021", 0.3, 0.56, "powder"),
}
