<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Sample videos

- `intersection.mp4`: a small city junction seen from a fixed camera on a mast, 20 seconds
  long, with five cars and one crash at t = 14.0 s.
- `conveyor_cups10.mp4`: ten cups on a conveyor belt seen from above, 30 seconds long. One is
  blue and squashed, and one is broken.

Each clip has a `-tracked.mp4` copy with the tracker's boxes and IDs drawn on. The cups copy
was tracked with the object list `mug, blue mug`.

Each clip also has a video prompt in [`../src/sample-prompts.json`](../src/sample-prompts.json),
keyed by the SHA-256 of the file. Uploading a clip unchanged fills in its prompt, which can be
edited from the **Video prompt** button. A re-encoded or edited clip has a new checksum, so its
entry in that file has to be updated with it.

The Helm chart adds both clips to the library at startup (`samples.preload` in
`values.yaml`). CI builds them into an image from the [`Dockerfile`](Dockerfile) here, since
a chart cannot carry them. The image is `FROM scratch` and holds only the clips and a small
copier ([`copy-samples.go`](copy-samples.go)); a new clip to preload has to be added to its
`COPY` line too.

## Source and license

### `intersection.mp4`

Not stock footage. We made it for this blueprint. The road, the markings, the kerbs, the
pavements, the buildings around, the tyre marks, the debris and all the plates are built by
code, and Blender renders the clip.

The car models come from BlenderKit and all five are Royalty Free:

| car | asset | author |
|---|---|---|
| taxi | [`222f3511…`](https://www.blenderkit.com/asset-gallery-detail/222f3511-34c3-4dee-bf5d-298cc0091434/) | Suzanne studio |
| pickup | [`923af580…`](https://www.blenderkit.com/asset-gallery-detail/923af580-e0fa-491e-aa82-279ddc861a0b/) | Ermia J |
| police car | [`0f4fcd78…`](https://www.blenderkit.com/asset-gallery-detail/0f4fcd78-5d1c-4efa-a540-5fb341f46ed9/) | Suzanne studio |
| compact SUV | [`266af5fb…`](https://www.blenderkit.com/asset-gallery-detail/266af5fb-dbd5-40e7-94c6-f780c6158231/) | Nicky Reigns |
| large SUV | [`d3613434…`](https://www.blenderkit.com/asset-gallery-detail/d3613434-6921-4062-b469-441363eba17d/) | Kentik khudosovtsev |

The sky and the surface textures come from Poly Haven and are CC0:
[qwantani_late_afternoon_puresky](https://polyhaven.com/a/qwantani_late_afternoon_puresky)
for the sun and the sky,
[aerial_asphalt_01](https://polyhaven.com/a/aerial_asphalt_01) for the road,
[square_concrete_pavers](https://polyhaven.com/a/square_concrete_pavers) for the
pavement and
[concrete_pavement_03](https://polyhaven.com/a/concrete_pavement_03) for the
kerbs.

Nothing in the clip is CC-BY, so the frames carry no attribution duty. We list
the authors here for provenance.

The BlenderKit Royalty Free licence allows commercial use of the rendered
frames, but it does not allow us to redistribute the models themselves. This is why the
repository holds the rendered video only, and not the `.blend` source files.

### `conveyor_cups10.mp4`

Not stock footage. We made it for this blueprint. The
camera looks straight down at the belt, so the frame shows the belt, the two
metal rails and the cups. All of it is built by code: the belt and its plate
pattern, the rails, the lights and all ten cups. Blender renders the clip. The
two defects are made by code too: the blue cup is squashed out of round, and the
white cup is broken into pieces. No 3D model in the clip
comes from an outside source.

The belt pattern and the cup glaze are procedural shaders, not image textures.
Two image assets from Poly Haven affect what you see in the frame, and both are
CC0:

| asset | where it is used |
|---|---|
| [rubberized_track](https://polyhaven.com/a/rubberized_track) | fine grain on the belt. We use only its relief and roughness maps, and the colour of the belt is our own |
| [abandoned_factory_canteen_01](https://polyhaven.com/a/abandoned_factory_canteen_01) | the HDRI for soft ambient light and for the reflections on the metal rails |

Nothing in the clip is CC-BY or Royalty Free, so the frames carry no
attribution duty. We list the assets here for provenance.

### Tracked copies

The `-tracked.mp4` files are made by this blueprint from the clips above and carry the same
terms.
