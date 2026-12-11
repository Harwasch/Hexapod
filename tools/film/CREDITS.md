# Hillside film: asset credits

Every external asset is CC0 (public domain dedication). Credit is not required, but given here. The machine-readable
list with URLs and sha256 hashes is `tools/film/assets.toml`; `tools/film/blender/world/fetch_assets.py` downloads
and checks them.

| Asset                                                        | Author             | Source                                                    | Licence                              | Used for                         |
| ------------------------------------------------------------ | ------------------ | --------------------------------------------------------- | ------------------------------------ | -------------------------------- |
| Bark Willow 02 (2k: colour, normal, roughness, displacement) | Charlotte Baglioni | [Poly Haven](https://polyhaven.com/a/bark_willow_02)      | [CC0](https://polyhaven.com/license) | Oak trunks and limbs             |
| Brown Mud Dry (2k: colour, normal, roughness, displacement)  | Rob Tuytel         | [Poly Haven](https://polyhaven.com/a/brown_mud_dry)       | [CC0](https://polyhaven.com/license) | Dry soil between the grass       |
| Brushed Concrete 03 (2k: colour, normal, roughness)          | Amal Kumar         | [Poly Haven](https://polyhaven.com/a/brushed_concrete_03) | [CC0](https://polyhaven.com/license) | Urban still: sidewalk, kerb      |
| Asphalt 02 (2k: colour, normal, roughness)                   | Rob Tuytel         | [Poly Haven](https://polyhaven.com/a/asphalt_02)          | [CC0](https://polyhaven.com/license) | Urban still: bike path, street   |
| Leafy Grass (2k: colour, normal, roughness)                  | Charlotte Baglioni | [Poly Haven](https://polyhaven.com/a/leafy_grass)         | [CC0](https://polyhaven.com/license) | Urban still: verge soil          |
| Park Parking HDRI (8k)                                       | Andreas Mischok    | [Poly Haven](https://polyhaven.com/a/park_parking)        | [CC0](https://polyhaven.com/license) | Urban still: sky, sun, far trees |

Built procedurally in Blender (no external asset): the grass, the oak and shrub models, the Scotch broom, the
flagging tape, the sky (Blender's Nishita model) and the haze.

## The real place

The hillside is a real one: the hills above Figueroa Creek in the Santa Ynez Valley, California (34.6845 N,
120.0299 W, just south of the demo's Oak Bench Ranch outline), built from US public-domain data, both flown in 2018. The originating
agencies are acknowledged as their metadata asks; nothing here implies their endorsement. Sources, windows and
sha256 hashes: `[[source]]` in `tools/film/assets.toml`; the fetch and the derivation: `tools/film/site/`.

| Data                                                                                         | Source                                                                                                                                 | Licence                                                                                                                                                                                                      | Used for                                                       |
| -------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------- |
| USGS 3DEP 1 m bare-earth DEM, lidar project CA_SoCal_Wildfires_B4_2018 (flown 2018-05 to 10) | [U.S. Geological Survey, 3D Elevation Program](https://www.sciencebase.gov/catalog/item/5eaa524d82cefae35a22227d)                      | [Public domain (U.S. Government work)](https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects/CA_SoCal_Wildfires_B4_2018/metadata/USGS_one_meter_x77y385_CA_SoCal_Wildfires_B4_2018_meta.xml) | The terrain, out to 1.3 km                                     |
| USGS 3DEP seamless elevation, 30 m from the 3DEP ImageServer (fetched 2026-12-10)            | [U.S. Geological Survey, 3D Elevation Program](https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer)       | [Public domain (U.S. Government work)](https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits)                                                                                    | The hills and horizon, 3 to 7 km out                           |
| USDA NAIP 2018 0.6 m four-band orthoimagery (2018-07-15 and 2018-07-22)                      | [USDA FPAC-BC Aerial Photography Field Office](https://planetarycomputer.microsoft.com/dataset/naip), via Microsoft Planetary Computer | [Public domain, use constraints none](https://naipeuwest.blob.core.windows.net/naip/v002/ca/2018/ca_fgdc_2018/34120/m_3412024_ne_10_060_20180715.txt)                                                        | The ground's colour variation; where the oaks and shrubs stand |

How the data were modified (the DEM's metadata asks every user to say so):

- **DEM:** read as windows; resampled bilinearly onto the film's rotated frame (origin at the swath centre, up the
  slope = true bearing 357 degrees) on 0.5, 2, 10, 25 and 50 m grids (the last two from the 30 m service), Gaussian-smoothed before the coarser ones; heights
  shifted to the film's datum.
- **NAIP:** resampled onto the same frame; its midday terrain shading divided out (85 % of a fitted lambert term for
  the 2018-07-15 sun); tree crowns and their shadows filled with the surrounding ground; used as a ratio to its own
  grass colour, toned 20 % toward grey and toward straw, over the film's palette; the swales (ground below
  its neighbourhood in the DEM) tinted grey-green. Cattle terracettes are drawn along the DEM's contours. Tree crowns were segmented into single trees (oak
  positions and crown widths) and its dark brush into shrub positions; the oak and shrub models are the film's own.
