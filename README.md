This is my WIP blender toolkit for working with KCD2 files in Blender 4.3.

The repo contains the `KCD2 Toolkit` blender addon and a custom branch of the `BCry Exporter` Addon, so make sure you remove the original addon if you have it installed.
This will (hopefully) be updated regularly, as I add/fix things.

Copy the `io_KCD2_Blender_Toolkit` & `io_bcry_exporter` files to the blender addon directory, \
usually found at: `\AppData\Roaming\Blender Foundation\Blender\4.3\scripts\addons`

You can find the Import tool in the right hand tools panel, alongside BCry Exporter. Toggle this with `N` if you cant see it.

Tutorials/Documentation: https://github.com/LuneMods/KCD2-Blender-Toolkit/tree/main/Tutorials

Templates: https://github.com/LuneMods/KCD2-Blender-Toolkit/tree/main/Templates

Current features:
- Directly importing .skin & .cgf files
- Vertex Colors (RGB and Alpha layers)
- Exporting to .skin & .cgf using a custom branch of BCry Exporter

I have tested creating the following Assets & can confirm that they work (mostly):
- Weapons
- Helmets (need to modify the visor bone roll -180 deg in edit mode)
- Clothing
- Body Meshes (there might be some funky morphtargets missing but seems OK in practice?) 

### Native KCD2 clothing morph round-trip (experimental)

For the separate preview workflow on edited meshes, see [Clothing morph transfer](Research/clothing_morph_transfer.md).

In the KCD2 Toolkit sidebar, select **Import Native Clothing Morphs (.skin)** and
choose a base (LOD0) skin. This opens an unrigged inspection mesh with shape keys
in compiled render-vertex order. In **Object Data Properties → Shape Keys**,
inspect a target with its slider, or edit the shape key itself. Select **Export
Native Clothing Morphs (.skin)** and choose a new output file. Keep the unmodified
source at its import path. The source is checked against its import hash. The
Blender object is a preview; it does not display the full skin rig.

In the export file dialog, enable **Export Edited Morph Targets** to write shape
key edits. It defaults to off, preserving the original native morph data byte for
byte. It does not strip stock morphs or enable morph export on rebuilt meshes.

For the supported CrCh 0x746 single-mesh layout with one 0x802 morph chunk, the
native export keeps all source chunks and replaces only the packed values of
existing morphs. An unchanged round-trip is byte-identical. Fixed topology,
original base coordinates, original morph names, existing affected vertex
ranges and encodable displacement bounds are required. The exporter rejects
unsupported edits instead of writing a broken mesh. It does **not** rebuild
topology, skinning, other native clothing data, or LODs, or export the original
source in place. The normal BCry flow refuses objects tagged with native
clothing data to avoid silently stripping it.

Local regression checks with original LOD0 fixtures you supply:

```sh
blender -b --factory-startup --python-exit-code 1 \
  --python tests/check_native_morph_roundtrip.py -- /path/to/one.skin /path/to/two.skin
```

The check exercises both Blender operators, byte-identical export, a controlled
one-byte morph change and rejection of base mesh edits. No game assets are
bundled. KCD2 in-game fitting, remeshed skin export and regeneration of
dependent data remain unverified.
