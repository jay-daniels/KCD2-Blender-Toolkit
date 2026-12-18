# Clothing morphs: source, transfer, and game export

## Status

* **Native preview and unchanged-geometry export:** import a supported compiled LOD0 `.skin`. Export retains the original compiled mesh, rig and all non-morph chunks, allowing edits within the existing morph spans and quantized bounds.
* **Transfer onto edited geometry:** the transfer can produce Blender shape keys on a separate target with a reviewed binding map. The first binding pass suggests **exact coincident matches with equivalent motion**, optionally using an unchanged source UV layer. A separate 3D projection pass suggests triangle bindings inside an explicitly chosen patch, with no UV dependency. It does not silently choose seam sides, fit a dissimilar template, or infer attachments from material names. Individual surface and attachment bindings are explicit.
* **Rebuilt native mesh export is not implemented.** A shape-key preview is not a game asset. The native exporter and BCry guard intentionally refuse this case rather than returning a file that dropped clothing data. KCD2 validation of rebuilt meshes remains open.

## Why bind first?

A morph stores a displacement for each affected compiled render vertex. UV, normal and other seams can split several render vertices at one position. They can have different morph values. Comparing only coordinates or using the closest point on the unfiltered source can attach the wrong side of a fold or seam.

Geometric correspondence followed by deformation transfer is an established approach, including between different tessellations. See Sumner and Popović, [Deformation Transfer for Triangle Meshes](https://people.csail.mit.edu/sumner/research/deftransfer/) (SIGGRAPH). This add-on implements a narrower local binding method, **not** their full template fitting and global solver. For substantially different designs, establish correspondences at strap edges, seams and mounts before transferring anything. Prefer the original version of the same item; use additional originals as independent comparisons, not as arbitrary averages. Blender's [relative Shape Keys](https://docs.blender.org/manual/en/5.0/animation/shape_keys/shape_keys_panel.html) allow preview at intermediate weights.

## Blender workflow

1. Use **Import Native Clothing Morphs (.skin)** for the source. It is an inspection object in exact compiled vertex order, not a fully shaded or rigged import.
2. On a separate editable copy, align the target in the same model space, apply transforms, and remove/apply modifiers deliberately. Do not apply transforms to a posed display scene in lieu of aligning model space. The target must have unique mesh data and no existing shape keys.
3. Select the preview and the target, making the target active. Use **Create Morph Binding Map** to create a new JSON without overwriting an existing one. If the target retains the original UVs, enter their exact layer name in **Original UV Layer**. Do not select a repacked atlas. All corners must be recognized before UVs can narrow an ambiguous position, and differing morphs remain unassigned. The list is indexed by target vertex. `null` means unassigned. The JSON is bound to the exact source bytes and to target point order, coordinates, and face connectivity.
4. For a remodeled leather patch, select the corresponding native faces (only the correct side) on the reference in Edit Mode. Return to Object Mode. Assign the corresponding target points to a named vertex group. With both objects selected and target active, use **Project 3D Morph Patch (Binding Map)**, naming the input map, target group and a *new* JSON output. Default reach 3 mm in the model space used by the stock Duel fixture; the default competing-surface margin is 0.1 mm. Nearby clashing alternatives and out-of-range points remain visibly unassigned in the map. Project one patch at a time; it never replaces reviewed bindings.
5. Review the remaining assignments using original indices or explicit landmarks. Use the same rigid attachment triangle for all vertices within one rigid island. Do not pass rigid hardware through the pointwise leather projection or mark unassigned points fixed just to get a preview.
6. With the same two objects selected, use **Apply Morph Binding Map (Preview)**. Review all source shapes at zero, intermediate, and full weight. Inspect seams, leather offset, stiff parts, and scabbard/blade registration. Compare against the original under equivalent poses.

### Version 1 entries

| Entry | Meaning |
| --- | --- |
| `{"vertex": 123}` | Use that exact compiled vertex's delta, validated against the coincident base point. |
| `{"triangle": 9, "weights": [0.2, 0.3, 0.5]}` | Follow that native triangle's interpolated point. Rotate the target's local offset with the triangle's orthonormal frame. |
| `{"rigid_triangle": 9}` | Share one rigid transform defined by a known attachment triangle. Distances inside the island remain unchanged at full target strength; intermediate Blender shape-key blends are linear and can introduce slight contraction during rotation. Inspect those weights explicitly. |
| `{"fixed": true}` | Intentionally do not move this point in any source morph. |
| `null` | Unresolved; applying the map fails without adding any shape keys. |

Triangle ordinals index the faces of the native preview, not triangles generated from the edited mesh. A triangle must be nondegenerate in the base and each target; otherwise the operation stops. Allowing a fixed point is an explicit author decision and is not an alternate default. Save the mapping with the working source when it is safe to do so; avoid publishing extracted game data or asset-derived maps with the add-on.

## Native rebuild gate

Before producing a game asset with different topology, establish how the compiler assigns final render indices, which indices are referenced by skin streams and clothing feature chunks, and how the companion LODs are produced. Do not transplant chunks keyed by old topology. Verify the new file with an independent reader/compiler where possible, then on a real character in the game with an outfit that exercises each extension morph. Compare the neutral and extended shapes, visible seams and all LOD transitions. Neither a Blender view nor an unchanged-geometry byte-identical round trip verifies native rebuilding.

With locally extracted fixtures:
```sh
blender -b --factory-startup --python-exit-code 1 \
  --python tests/check_morph_binding.py -- /path/to/duel.skin [/path/to/edited.blend]
blender -b --factory-startup --python-exit-code 1 \
  --python tests/check_native_morph_roundtrip.py -- /path/to/duel.skin
```
