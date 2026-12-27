# 0023. Use published site thumbnails on the scene index

The index follows the same link as the scan gallery from a scene's `captureId`
through the capture's `siteId` to the site's `thumbnailUrl`. It reads the public
catalog only for linked scenes and stops paging captures once it finds all the
links. A missing link, unavailable catalog or broken image leaves a plain tile.
This avoids starting a renderer or downloading 3D previews to browse scenes.

The operator's active scene IDs determine Live. The sensor roster determines
Simulated, independently of presence. Only a successful snapshot opens a room,
and only an online room runs the timeline.
