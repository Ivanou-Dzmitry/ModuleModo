# ModuleModo

Procedural low-poly wall modules for Blender 5.2+.

![preview](docimg/preview.png)

A building assembled from the modules, and a close-up of the facade. The topology is clean: quads and triangles only, no T-junctions, and only corner vertices on the module edges, so neighbouring modules weld.

![a building made of modules](docimg/building.png)

**Add > Mesh > Wall Module**, or the **ModuleModo** tab in the 3D viewport sidebar, where the 49 buttons are grouped into collapsible sections (Windows, Doors and Entrance, Corners, Bay Windows, Balcony and Loggia, Other) and related variants share a row. All parameters live in the redo panel, so they can be tweaked right after creation.

![the ModuleModo panel and the redo panel](docimg/panel.png)

*The screenshot is from version 0.20.0; the current panel has more buttons.*

The module is built the way you would model it by hand: **plane, inset, extrude**.

- One plane at Y=0 facing +Y (default 3 x 3 m), no thickness and no back side
- The opening is inset into four faces with diagonals from the wall corners to the opening corners, then its inner fill (quads and one triangle) is pushed back by `Depth` towards -Y
- Opening: window, door (open at the floor) or solid plane; size, offset, height from floor
- Corner module: two window walls meeting at an outer corner, with the plinth and cornice wrapping around it (windows on both walls or on one)
- Inner corner module: the matching inner corner, bands mitred along one diagonal
- Bay window (oriel), splayed or box, with windows only; a full-height variant with no top or bottom stacks into floors (plinth on the ground floor, cornice on the top one)
- Plinth (bottom band) and cornice (top band) for any module: full-width rectangles extruded out of the wall (the plinth keeps its bottom face), open at the sides so neighbouring modules continue them
- Door with a threshold; entrance module: 1-3 doors on a threshold with a porch slab (no bottom face, it stands on the ground) and an optional canopy slab
- Raised entrance with stairs: a 4 m module with a landing 1 m above the ground and steps up from the ground (adjustable rise, step count and tread depth); its side edges match neighbouring 4 m modules
- Loggia module: a recess in the facade (three extrudes) with a parapet in front, with a door and a window or a single door on its back wall
- Loggia with a niche below: a 4 m module for the ground floors under a loggia, with a П-shaped niche (1 m deep, open at the bottom) in the lower wall; a pier is left on both sides, so the side edges keep only their corners
- Balcony module: door and window side by side with tops aligned, optional balcony slab under them (a thick, long sill)
- 1 to 3 openings, side by side or stacked (windows); the wall is cut into one cell per opening, each cell gets its own inset and extrude
- Arched top: round or pointed (gothic) arch, arch rise and segment count; the wall above the arch is a fan from the two top corners
- Underground module (3 x 0.5 m, built below level 0, pivot at Z=0), the same band above the ground (Ground Band) and an attic / technical floor (3 x 1 m, with an optional small square window and cornice) for stacking whole buildings
- Shutters as separate objects (children of the module, origin on the hinge axis) for straight, round and pointed windows
- Pediment (a gable over a straight top), keystone at the top of an arch band, a panel under or above the window, a belt course with a plain strip above it, and pilasters at the ends of the module
- Window frame: two posts and a head round the window (an arch band over an arch), extruded out of the wall; without a sill it is a closed ring (a П for a door), with a sill the frame stands on it as a separate body; the frame can also be recessed: pushed into the wall, with the window stepping in once more behind it (seen from above: wall, frame face, window)
- Window trim: a trapezoid lintel over a straight top and an arch band round round or pointed arches, extruded out of the wall
- Window sill (optional, or use the "Window Wall (No Sill)" button): the plane rectangle under the window extruded out towards +Y (thickness, depth)
- Pivot at the bottom center or the bottom-left corner
- Smooth by Angle (default 30 degrees): flat faces stay flat, steps along an arch get smooth shading, 90 degree corners stay hard; no modifier
- Auto UV right after modeling: cube projection and Pack Islands without rotation, margin 0.01 (the same recipe as Auto UV in TechArt Tools)
- Export block at the bottom of the panel: **Export FBX** saves each selected module (with its shutters) as its own FBX file at the world origin, into a folder you choose; **Open Folder** shows that folder in the file manager
- Modules are named from their settings, and the FBX file gets the same name: `<kind>_<height>-<width>-<features>`, where the size is that of the main opening in metres and `p` is the decimal mark, e.g. `win_1p4-1p2-corn` (a 1.4 x 1.2 m window with a cornice) or `door_2p1-0p9`
- **Live modules**: the settings stay on the module. Select it and the **Active Module** panel at the top of the ModuleModo tab shows every setting; change one and the module is rebuilt in place, shutters included. A module made in an earlier version gets an **Edit Settings** button. A rebuild replaces the mesh, so hand edits of the mesh are lost
- **Handles in the viewport** on a selected module of any kind except the corners. The colour says what a handle does: teal moves along the wall (width, edges, gap), gold moves up and down (height, floor, thickness), magenta pulls in and out (depth, projection); grey sets the size of the module. Depth is one colour everywhere. Handles of small details (frame, trim, sill, panels, shutters, bands, keystone, canopy) are the paler shade of the same colour. What each one is attached to shows from where it stands. A dragged opening sticks to the middle of the module, and a button next to the dot centres it again. The **Reset** button in the Active Module panel puts every setting back to its initial value (the type, size and pivot stay). The numbers show while you drag, and the **Handles in the Viewport** button in the panel hides them
- **Sizes stay inside the module**: a window, door, loggia or bay cannot be wider or higher than the module, and the numbers in the panel show what is really built. Door Step is at least 5 cm (a balcony door without a slab stands on a threshold too), Sill Thickness at least 5 cm, the plinth and the cornice at most 1 m
- **My Presets**: **Save Settings as Preset...** keeps the settings of the active module under a name of your own and adds a button for it; the presets are files in the add-on's user folder, so they survive updates

![topology](docimg/topology.png)

Build the installable zip with `build.ps1`.

## Refboard Builder

A browser tool that turns photos of a building and its facade modules into a reference board (1980×1020 PNG):
general view, module layout with dimensions, module row and material palette. Photos stay on your computer.

Open it at <https://ivanou-dzmitry.github.io/ModuleModo/tools/refboard/>. Source and usage: [tools/refboard](tools/refboard/README.md).

## License

Free and open source under the [GNU GPL v3 or later](LICENSE) (the same family of licenses as Blender itself). You can use the modules you generate in any project, commercial ones included.
