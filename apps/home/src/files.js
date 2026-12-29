// The address of every 3D file and picture in models/, by its path there. The build renames each
// one after its contents, so browsers can keep them for good.
const FILES = import.meta.glob("../models/**/*.{mesh,webp}", {
  eager: true,
  query: "?url",
  import: "default",
});

export function file(path) {
  const url = FILES[`../models/${path}`];
  if (!url) throw new Error(`models/${path} is not in the build`);
  return url;
}
