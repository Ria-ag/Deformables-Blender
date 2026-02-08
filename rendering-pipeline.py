import bpy, bmesh, math, os, random, time, subprocess
from mathutils import Vector
from enum import Enum

OUTPUT_DIR = r"C:\Users\Ria\Documents\renders"
HDRI_PATH = r"C:\Users\Ria\Downloads\lebombo_4k.exr"
CAM_ANGLES = ['front', 'top', 'side']
STILL_RES = (1920, 1080)
ANIM_FRAMES = 80
ANIM_FPS = 24
CYCLES_SAMPLES = 32
RUN_ID = time.strftime("%Y%m%d_%H%M%S")
BASE_RUN_DIR = os.path.join(OUTPUT_DIR, f"run_{RUN_ID}")
os.makedirs(BASE_RUN_DIR, exist_ok=True)
MAX_CACHE_FRAMES = 120
layer_height = 0.02
pixels_per_layer = 6
max_band_layers = 5
palette = [
    (0.85, 0.12, 0.12, 1.0),  # red
    (0.12, 0.6, 0.12, 1.0),   # green
    (0.12, 0.25, 0.85, 1.0),  # blue
    (0.95, 0.9, 0.12, 1.0)    # yellow
]
image_width = 512

class PatternType(Enum):
    STRIPES = "stripes"
    BARCODE = "barcode"
    DOTS = "dots"
    WIREFRAME = "wireframe"
    
def clear_scene(keep_collections=False):  
    try:
        bpy.ops.ptcache.free_bake_all()
    except:
        pass
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    for m in list(bpy.data.materials):
        bpy.data.materials.remove(m, do_unlink=True)
    for img in list(bpy.data.images):
        if img.name not in ['Render Result', 'Viewer Node']:
            bpy.data.images.remove(img, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        bpy.data.meshes.remove(mesh, do_unlink=True)
    for cam in list(bpy.data.cameras):
        bpy.data.cameras.remove(cam, do_unlink=True)
    for light in list(bpy.data.lights):
        bpy.data.lights.remove(light, do_unlink=True)
    for _ in range(3):
        bpy.ops.outliner.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)

def set_active(obj):
    if obj is None:
        raise RuntimeError("set_active: obj is None")
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    if bpy.context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

def ensure_world_hdri(hdri_path=HDRI_PATH):
    sc = bpy.context.scene
    sc.world.use_nodes = True
    wn = sc.world.node_tree.nodes
    wl = sc.world.node_tree.links
    wn.clear()
    bg = wn.new(type='ShaderNodeBackground')
    env = wn.new(type='ShaderNodeTexEnvironment')
    out = wn.new(type='ShaderNodeOutputWorld')
    env.image = bpy.data.images.load(hdri_path)
    wl.new(env.outputs['Color'], bg.inputs['Color'])
    wl.new(bg.outputs['Background'], out.inputs['Surface'])
    bg.inputs['Strength'].default_value = 1.0

def setup_render_defaults(run_dir=BASE_RUN_DIR):
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    sc.cycles.device = 'GPU'
    sc.cycles.samples = CYCLES_SAMPLES
    sc.render.resolution_x, sc.render.resolution_y = STILL_RES
    sc.render.image_settings.color_mode = 'RGB'
    sc.frame_start = 1
    sc.frame_end = ANIM_FRAMES
    sc.render.fps = ANIM_FPS
    
def add_3dprint_bump(nodes, links, principled):
    """Adds Z-layer 3D print ridge bump to a Principled BSDF"""

    texcoord = nodes.new("ShaderNodeTexCoord")
    texcoord.location = (-800, -300)

    separate = nodes.new("ShaderNodeSeparateXYZ")
    separate.location = (-600, -300)
    links.new(texcoord.outputs['Generated'], separate.inputs['Vector'])

    modulo = nodes.new("ShaderNodeMath")
    modulo.operation = 'MODULO'
    modulo.inputs[1].default_value = layer_height
    modulo.location = (-400, -300)
    links.new(separate.outputs['Z'], modulo.inputs[0])

    scale = nodes.new("ShaderNodeMath")
    scale.operation = 'MULTIPLY'
    scale.inputs[1].default_value = 1.0 / layer_height
    scale.location = (-200, -300)
    links.new(modulo.outputs['Value'], scale.inputs[0])

    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.location = (0, -300)
    ramp.color_ramp.elements[0].position = 0.45
    ramp.color_ramp.elements[1].position = 0.55
    ramp.color_ramp.elements[0].color = (1, 1, 1, 1)
    ramp.color_ramp.elements[1].color = (0, 0, 0, 1)
    links.new(scale.outputs['Value'], ramp.inputs['Fac'])

    bump = nodes.new("ShaderNodeBump")
    bump.location = (200, -300)
    bump.inputs['Strength'].default_value = 0.35
    bump.inputs['Distance'].default_value = 0.04
    links.new(ramp.outputs['Color'], bump.inputs['Height'])

    links.new(bump.outputs['Normal'], principled.inputs['Normal'])


def apply_layercode_vertex_colors(obj, pattern=PatternType.STRIPES):
    """Apply layer-based colors directly to vertices - no UV mapping needed"""
    mesh = obj.data
    
    # Get vertex Z coordinates
    verts = [v.co.z for v in mesh.vertices]
    zmin, zmax = min(verts), max(verts)
    height = zmax - zmin
    
    # Calculate number of layers
    num_layers = max(1, math.ceil(height / layer_height))
    
    # Create vertex color layer
    if not mesh.vertex_colors:
        mesh.vertex_colors.new(name="LayerCode")
    color_layer = mesh.vertex_colors.active
    
    # Generate layer pattern
    layer_pattern = generate_layer_pattern(pattern, num_layers)
    
    # Quantize each vertex to its layer boundary
    vertex_colors = []
    for vert in mesh.vertices:
        # Calculate normalized height (0 to 1)
        normalized_z = (vert.co.z - zmin) / height
        # Convert to layer number (0 to num_layers-1)
        layer_idx = int(normalized_z * num_layers)
        # Clamp to valid range
        layer_idx = max(0, min(layer_idx, num_layers - 1))
        vertex_colors.append(layer_pattern[layer_idx])
    
    # Apply colors to vertex loops
    for poly in mesh.polygons:
        for loop_idx in poly.loop_indices:
            loop = mesh.loops[loop_idx]
            color_layer.data[loop_idx].color = vertex_colors[loop.vertex_index]


def generate_layer_pattern(pattern, num_layers):
    """Generate color pattern for layers - FIXED VERSION"""
    colors = []
    
    if pattern == PatternType.STRIPES:
        # Random stripe widths
        stripe_widths = []
        current_layer = 0
        while current_layer < num_layers:
            width = random.randint(3, 15)
            stripe_widths.append(width)
            current_layer += width
        
        # Assign colors based on pre-generated widths
        current_layer = 0
        color_idx = 0
        for width in stripe_widths:
            for i in range(width):
                if current_layer < num_layers:
                    colors.append(palette[color_idx % len(palette)])
                    current_layer += 1
            color_idx += 1
                
    elif pattern == PatternType.BARCODE:
        current_layer = 0
        while current_layer < num_layers:
            width = random.randint(1, 8)
            # Random color choice (black or white)
            color = (1, 1, 1, 1) if random.random() > 0.5 else (0, 0, 0, 1)
            for i in range(width):
                if current_layer < num_layers:
                    colors.append(color)
                    current_layer += 1
                
    elif pattern == PatternType.DOTS:
        for i in range(num_layers):
            if (i % 20) < 10:
                colors.append((0, 0, 0, 1))
            else:
                colors.append((1, 1, 1, 1))
    
    return colors


def create_procedural_stripe_material(pattern, num_layers, layer_pattern):
    """Create procedural material for stripes/barcode based on Z coordinate"""
    mat = bpy.data.materials.new(f"ProceduralStripes_{pattern.value}")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()
    
    # Texture Coordinate
    texcoord = nodes.new("ShaderNodeTexCoord")
    texcoord.location = (-800, 300)
    
    # Separate XYZ to get Z coordinate
    separate = nodes.new("ShaderNodeSeparateXYZ")
    separate.location = (-600, 300)
    links.new(texcoord.outputs['Object'], separate.inputs['Vector'])
    
    # Map Z to layer index using modulo and multiply
    # Scale Z to number of layers
    multiply = nodes.new("ShaderNodeMath")
    multiply.operation = 'MULTIPLY'
    multiply.location = (-400, 300)
    multiply.inputs[1].default_value = num_layers
    links.new(separate.outputs['Z'], multiply.inputs[0])
    
    # Floor to get integer layer index
    floor = nodes.new("ShaderNodeMath")
    floor.operation = 'FLOOR'
    floor.location = (-200, 300)
    links.new(multiply.outputs['Value'], floor.inputs[0])
    
    # Divide by num_layers to normalize back to 0-1 range for ColorRamp
    divide = nodes.new("ShaderNodeMath")
    divide.operation = 'DIVIDE'
    divide.location = (-200, 150)
    divide.inputs[1].default_value = max(num_layers - 1, 1)
    links.new(floor.outputs['Value'], divide.inputs[0])
    
    # Create ColorRamp with stops for each layer
    colorramp = nodes.new("ShaderNodeValToRGB")
    colorramp.location = (0, 300)
    colorramp.color_ramp.interpolation = 'CONSTANT'
    
    # ColorRamp starts with 2 elements by default
    elements = colorramp.color_ramp.elements
    
    # Set first element
    if len(layer_pattern) > 0:
        elements[0].position = 0.0
        elements[0].color = layer_pattern[0]
    
    # Set second element
    if len(layer_pattern) > 1:
        elements[1].position = 1.0 / max(num_layers - 1, 1)
        elements[1].color = layer_pattern[1]
    
    # Add remaining elements
    for i in range(2, len(layer_pattern)):
        pos = i / max(num_layers - 1, 1)
        elem = elements.new(pos)
        elem.color = layer_pattern[i]
    
    # Make sure last element is at position 1.0
    if len(layer_pattern) > 0:
        elements[-1].position = 1.0
    
    links.new(divide.outputs['Value'], colorramp.inputs['Fac'])
    
    # Principled BSDF
    principled = nodes.new("ShaderNodeBsdfPrincipled")
    principled.location = (300, 0)
    principled.inputs['Roughness'].default_value = 0.7
    principled.inputs['Metallic'].default_value = 0.1
    
    links.new(colorramp.outputs['Color'], principled.inputs['Base Color'])
    
    # Output
    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (600, 0)
    links.new(principled.outputs['BSDF'], output.inputs['Surface'])
    
    # Add 3D print bump
    add_3dprint_bump(nodes, links, principled)
    
    return mat

def setup_360_rendering(obj, output_dir, spin_frames=8):
    """Setup 360 degree turntable rendering"""
    scene = bpy.context.scene
    
    # Create camera
    if scene.camera:
        bpy.data.objects.remove(scene.camera, do_unlink=True)
    
    cam_data = bpy.data.cameras.new("TurntableCam")
    cam = bpy.data.objects.new("TurntableCam", cam_data)
    bpy.context.collection.objects.link(cam)
    scene.camera = cam
    
    # Get object bounding box for better framing
    bbox_corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
    bbox_z_coords = [corner.z for corner in bbox_corners]
    bbox_center_z = (max(bbox_z_coords) + min(bbox_z_coords)) / 2
    
    # Position camera to frame object
    obj_center = Vector((obj.location.x, obj.location.y, bbox_center_z))
    obj_size = max(obj.dimensions)
    cam_distance = obj_size * 3.0  # Increased from 2.5 to ensure full framing
    
    cam.location = (obj_center.x + cam_distance, obj_center.y, obj_center.z)
    
    # Point camera at object center
    direction = obj_center - cam.location
    cam.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
    
    # Setup animation
    scene.frame_start = 1
    scene.frame_end = ANIM_FRAMES

    # Animate object rotation (turntable effect)
    obj.rotation_euler = (0, 0, 0)
    obj.keyframe_insert(data_path="rotation_euler", frame=1)
    
    obj.rotation_euler = (0, 0, math.radians(360))
    obj.keyframe_insert(data_path="rotation_euler", frame=spin_frames)

    # Set interpolation to linear
    ad = obj.animation_data
    action = ad.action

    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for fcurve in bag.fcurves:
                    for keyframe in fcurve.keyframe_points:
                        keyframe.interpolation = 'LINEAR'
                        
def animate_drop_after_spin(obj, start_frame=9, start_height=3.0):
    scene = bpy.context.scene

    obj.location.z = start_height
    obj.keyframe_insert(data_path="location", frame=start_frame)

    obj.location.z = 0.0
    obj.keyframe_insert(data_path="location", frame=scene.frame_end)

    # Ease-in gravity feel
    action = obj.animation_data.action
    
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for fcurve in bag.fcurves:
                    if "location" in fcurve.data_path:
                        for keyframe in fcurve.keyframe_points:
                            keyframe.interpolation = 'BEZIER'
                            keyframe.easing = "EASE_IN"
                            
def animate_drop(obj, shore_a, start_height=3.0):
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = ANIM_FRAMES
    obj.location.z = start_height
    obj.keyframe_insert(data_path="location", frame=1)
    plane = make_plane(location=(0, 0, 0))
    setup_softbody(obj, shore_a)
                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              
    return {"type": "drop", "frames": (1, ANIM_FRAMES)}

def create_dots_material():
    """Procedural polka dot material - FIXED: smaller, more numerous dots"""

    mat = bpy.data.materials.new(f"LayerCodeDots_{int(time.time())}")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()

    # Texture Coordinate
    texcoord = nodes.new("ShaderNodeTexCoord")
    texcoord.location = (-800, 0)

    # Mapping (controls spacing)
    mapping = nodes.new("ShaderNodeMapping")
    mapping.location = (-600, 0)
    mapping.inputs['Scale'].default_value = (1.0, 1.0, 1.0)

    links.new(texcoord.outputs['Generated'], mapping.inputs['Vector'])

    # Voronoi Texture (dots)
    voronoi = nodes.new("ShaderNodeTexVoronoi")
    voronoi.location = (-400, 0)
    voronoi.voronoi_dimensions = '3D'
    voronoi.feature = 'F1'
    voronoi.distance = 'EUCLIDEAN'
    voronoi.inputs['Scale'].default_value = 80.0
    voronoi.inputs['Randomness'].default_value = 1.0

    links.new(mapping.outputs['Vector'], voronoi.inputs['Vector'])

    # ColorRamp (dot size)
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.location = (-200, 0)
    ramp.color_ramp.interpolation = 'CONSTANT'

    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[1].position = 0.35

    ramp.color_ramp.elements[0].color = (0, 0, 0, 1)  # dots
    ramp.color_ramp.elements[1].color = (1, 1, 1, 1)  # background

    links.new(voronoi.outputs['Distance'], ramp.inputs['Fac'])

    # Principled BSDF
    principled = nodes.new("ShaderNodeBsdfPrincipled")
    principled.location = (200, 0)
    principled.inputs['Roughness'].default_value = 0.7

    links.new(ramp.outputs['Color'], principled.inputs['Base Color'])

    # Output
    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (400, 0)
    links.new(principled.outputs['BSDF'], output.inputs['Surface'])
    add_3dprint_bump(nodes, links, principled)

    return mat


def apply_wireframe_pattern(obj):
    """Apply wireframe with vertex colors for base"""
    set_active(obj)
    
    # Get mesh complexity
    num_verts = len(obj.data.vertices)
    
    # Adjust wireframe thickness based on object size
    obj_size = max(obj.dimensions)
    wire_thickness = obj_size * 0.01  # 1% of object size
    
    # Add wireframe modifier
    wire_mod = obj.modifiers.new(name="Wireframe", type='WIREFRAME')
    wire_mod.thickness = wire_thickness
    wire_mod.use_replace = False  # Keep original faces
    wire_mod.use_boundary = True
    wire_mod.use_even_offset = True
    wire_mod.material_offset = 1  # Use material slot 2 for edges
    
    # Material 0: Dark base for faces
    base_mat = bpy.data.materials.new("WireframeBase")
    base_mat.use_nodes = True
    base_nodes = base_mat.node_tree.nodes
    base_nodes.clear()
    
    principled_base = base_nodes.new(type="ShaderNodeBsdfPrincipled")
    principled_base.inputs['Base Color'].default_value = (0.15, 0.15, 0.15, 1.0)
    principled_base.inputs['Roughness'].default_value = 0.7
    
    output_base = base_nodes.new(type="ShaderNodeOutputMaterial")
    base_mat.node_tree.links.new(principled_base.outputs['BSDF'], output_base.inputs['Surface'])
    
    # Material 1: Bright edges
    edge_mat = bpy.data.materials.new("WireframeEdges")
    edge_mat.use_nodes = True
    edge_nodes = edge_mat.node_tree.nodes
    edge_nodes.clear()
    
    principled_edge = edge_nodes.new(type="ShaderNodeBsdfPrincipled")
    principled_edge.inputs['Base Color'].default_value = (1.0, 0.8, 0.1, 1.0)  # Bright yellow
    principled_edge.inputs['Roughness'].default_value = 0.3
    principled_edge.inputs['Metallic'].default_value = 0.6
    
    output_edge = edge_nodes.new(type="ShaderNodeOutputMaterial")
    edge_mat.node_tree.links.new(principled_edge.outputs['BSDF'], output_edge.inputs['Surface'])
    
    # Apply both materials
    obj.data.materials.clear()
    obj.data.materials.append(base_mat)
    obj.data.materials.append(edge_mat)
    add_3dprint_bump(base_nodes, base_mat.node_tree.links, principled_base)
    
    print(f"Applied wireframe: {num_verts} verts, thickness={wire_thickness:.4f}")

def apply_dots_pattern(obj):
    """Apply procedural dot pattern to object"""
    mat = create_dots_material()
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    
def make_3dprint_material(image, pattern, name_prefix='3DPrint', wire_color=True):
    mat = bpy.data.materials.new(f"Merged3DPrintMat_{pattern}")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    nodes.clear()
    
    node_tex_coord = nodes.new(type="ShaderNodeTexCoord")
    node_tex_coord.location = (-1000, 0)
    
    node_mapping = nodes.new(type="ShaderNodeMapping")
    node_mapping.location = (-800, 0)
    
    node_separate = nodes.new(type="ShaderNodeSeparateXYZ")
    node_separate.location = (-600, 0)
    
    links.new(node_tex_coord.outputs["Generated"], node_mapping.inputs["Vector"])
    links.new(node_mapping.outputs["Vector"], node_separate.inputs["Vector"])
    
    node_truncated_modulo = nodes.new(type="ShaderNodeMath")
    node_truncated_modulo.location = (-400, 0)
    node_truncated_modulo.operation = 'MODULO'
    node_truncated_modulo.inputs[1].default_value = layer_height
    
    node_math_multiply = nodes.new(type="ShaderNodeMath")
    node_math_multiply.location = (-200, 0)
    node_math_multiply.operation = 'MULTIPLY'
    node_math_multiply.inputs[1].default_value = 1.0 / layer_height
    
    node_color_ramp = nodes.new(type="ShaderNodeValToRGB")
    node_color_ramp.location = (0, 0)
    
    node_truncated_modulo2 = nodes.new(type="ShaderNodeMath")
    node_truncated_modulo2.location = (-400, -200)
    node_truncated_modulo2.operation = 'MODULO'
    node_truncated_modulo2.inputs[1].default_value = 0.005
    
    node_math_multiply2 = nodes.new(type="ShaderNodeMath")
    node_math_multiply2.location = (-200, -200)
    node_math_multiply2.operation = 'MULTIPLY'
    node_math_multiply2.inputs[1].default_value = 10
    
    node_color_ramp2 = nodes.new(type="ShaderNodeValToRGB")
    node_color_ramp2.location = (0, -200)
    
    links.new(node_separate.outputs["Z"], node_truncated_modulo.inputs[0])
    links.new(node_separate.outputs["X"], node_truncated_modulo2.inputs[0])
    links.new(node_truncated_modulo.outputs["Value"], node_math_multiply.inputs[0])
    links.new(node_math_multiply.outputs["Value"], node_color_ramp.inputs["Fac"])
    links.new(node_truncated_modulo2.outputs["Value"], node_math_multiply2.inputs[0])
    links.new(node_math_multiply2.outputs["Value"], node_color_ramp2.inputs["Fac"])
    
    node_bump = nodes.new(type="ShaderNodeBump")
    node_bump.location = (500, 0)
    node_bump.inputs['Strength'].default_value = 0.4
    node_bump.inputs['Distance'].default_value = 0.05
    
    node_principled = nodes.new(type="ShaderNodeBsdfPrincipled")
    node_principled.location = (700, 0)
    
    node_output = nodes.new(type="ShaderNodeOutputMaterial")
    node_output.location = (1000, 0)

    node_truncated_modulo3 = nodes.new(type="ShaderNodeMath")
    node_truncated_modulo3.location = (-400, -400)
    node_truncated_modulo3.operation = 'MODULO'
    node_truncated_modulo3.inputs[1].default_value = 0.005
    
    node_math_multiply3 = nodes.new(type="ShaderNodeMath")
    node_math_multiply3.location = (-200, -400)
    node_math_multiply3.operation = 'MULTIPLY'
    node_math_multiply3.inputs[1].default_value = 120
    
    node_color_ramp3 = nodes.new(type="ShaderNodeValToRGB")
    node_color_ramp3.location = (0, -400)
    
    node_mix_ridges = nodes.new(type="ShaderNodeMixRGB")
    node_mix_ridges.location = (300, -200)
    node_mix_ridges.blend_type = 'ADD'
    node_mix_ridges.inputs[0].default_value = 0.5
    
    links.new(node_separate.outputs["Y"], node_truncated_modulo3.inputs[0])
    links.new(node_truncated_modulo3.outputs["Value"], node_math_multiply3.inputs[0])
    links.new(node_math_multiply3.outputs["Value"], node_color_ramp3.inputs["Fac"])
    links.new(node_color_ramp.outputs["Color"], node_mix_ridges.inputs[1])
    links.new(node_color_ramp3.outputs["Color"], node_mix_ridges.inputs[2])
    links.new(node_mix_ridges.outputs["Color"], node_bump.inputs["Height"])
    
    links.new(node_bump.outputs["Normal"], node_principled.inputs["Normal"])
    links.new(node_principled.outputs["BSDF"], node_output.inputs["Surface"])
    
    for input_name, value in [
        ('Base Color', (0.09, 0.09, 0.09, 1)),
        ('Roughness', 0.7),
        ('Metallic', 0.1), 
        ('Specular', 0.3),
        ('Anisotropic', 0.5),
        ('Anisotropic Rotation', 0.8)
    ]:
        if input_name in node_principled.inputs:
            node_principled.inputs[input_name].default_value = value
    
    for ramp in (node_color_ramp, node_color_ramp2, node_color_ramp3):
        ramp.color_ramp.elements[0].position = 0.4
        ramp.color_ramp.elements[1].position = 0.5
        ramp.color_ramp.elements[0].color = (1, 1, 1, 1)
        ramp.color_ramp.elements[1].color = (0, 0, 0, 1)
    
    return mat

def render_360_with_pattern(obj, out_dir, pattern):
    """Render 360 degree views with any pattern"""
    ensure_world_hdri(HDRI_PATH)
    setup_render_defaults()
    set_active(obj)
    
    # Apply pattern based on type
    if pattern == PatternType.STRIPES or pattern == PatternType.BARCODE:
        # Get object bounds for material setup
        verts = [v.co.z for v in obj.data.vertices]
        zmin, zmax = min(verts), max(verts)
        height = zmax - zmin
        num_layers = max(1, math.ceil(height / layer_height))
        
        # Generate layer pattern
        layer_pattern = generate_layer_pattern(pattern, num_layers)
        
        # Use procedural shader approach (no vertex colors!)
        mat = create_procedural_stripe_material(pattern, num_layers, layer_pattern)
        obj.data.materials.clear()
        obj.data.materials.append(mat)
        # Smooth shading works fine with procedural approach
        bpy.ops.object.shade_smooth()
        
    elif pattern == PatternType.DOTS:
        # Procedural shader approach
        apply_dots_pattern(obj)
        # Shade smooth for dots
        bpy.ops.object.shade_smooth()
        
    elif pattern == PatternType.WIREFRAME:
        # Geometry modifier approach
        apply_wireframe_pattern(obj)
        # Shade smooth for wireframe
        bpy.ops.object.shade_smooth()
    
    # Setup 360 rendering
    num_frames = 8  # One image every 45 degrees
    setup_360_rendering(obj, out_dir, num_frames)
    animate_drop_after_spin(obj, start_frame=num_frames + 1)
    
    # Setup output
    scene = bpy.context.scene
    frame_dir = os.path.join(out_dir, f"{obj.name}_{pattern.value}_360")
    os.makedirs(frame_dir, exist_ok=True)
    
    if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = 'IMAGE'
    
    scene.render.filepath = os.path.join(frame_dir, "frame_")
    scene.render.use_file_extension = True
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.image_settings.color_depth = '8'

    scene = bpy.context.scene

    # ---- SPIN RENDER (IMAGES) ----
    scene.frame_start = 1
    scene.frame_end = num_frames

    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = os.path.join(frame_dir, "spin_")

    print("Rendering spin frames...")
    bpy.ops.render.render(animation=True)
    
#    # ---- DROP RENDER (VIDEO) ----
#    scene.frame_start = num_frames + 1
#    scene.frame_end = ANIM_FRAMES
#    
#    if hasattr(scene.render.image_settings, "media_type"):
#        scene.render.image_settings.media_type = 'VIDEO'

#    scene.render.image_settings.file_format = 'FFMPEG'
#    scene.render.ffmpeg.format = 'MPEG4'
#    scene.render.ffmpeg.codec = 'H264'
#    scene.render.ffmpeg.constant_rate_factor = 'MEDIUM'
#    scene.render.ffmpeg.ffmpeg_preset = 'GOOD'

#    video_path = os.path.join(frame_dir, f"{obj.name}_drop.mp4")
#    scene.render.filepath = video_path

#    print("Rendering drop video...")
    bpy.ops.render.render(animation=True)

    print(f"Rendered 360 views to: {frame_dir}")
    return frame_dir

def import_mesh(filepath):
    ext = os.path.splitext(filepath)[1].lower()
    if ext == ".stl":
        bpy.ops.wm.stl_import(filepath=filepath)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=filepath)
    elif ext == ".fbx":
        bpy.ops.wm.fbx_import(filepath=filepath)
    else:
        raise ValueError("Unsupported mesh format")

    return bpy.context.selected_objects[0]

def render_animation(obj, out_dir, shore_a, anim_type, frames=(1, ANIM_FRAMES)):
    """Render animation to video"""
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = frames
    if scene.camera:
        bpy.data.objects.remove(scene.camera, do_unlink=True)
    add_camera_for_object(obj, 'side', distance_factor=4.0)
    filepath = os.path.join(out_dir, f"{obj.name}_shore{shore_a}_{anim_type}_{RUN_ID}.mp4")
    scene.render.filepath = filepath
    
    if hasattr(scene.render.image_settings, "media_type"):
        scene.render.image_settings.media_type = 'VIDEO'
    
    scene.render.image_settings.file_format = 'FFMPEG'
    scene.render.ffmpeg.format = 'MPEG4'
    scene.render.ffmpeg.codec = 'H264'
    scene.render.ffmpeg.constant_rate_factor = 'MEDIUM'
    scene.render.ffmpeg.ffmpeg_preset = 'GOOD'
   
    print(f"=== STARTING BAKE for {obj.name} ===")
    start_time = time.time()
    try:
        bpy.ops.ptcache.free_bake_all()
        bpy.ops.ptcache.bake_all(bake=True)
    except Exception as e:
        print(f"Bake warning: {e}")
    
    bake_time = time.time() - start_time
    print(f"=== BAKE COMPLETE in {bake_time/60:.1f} minutes ===")
    print(f"=== STARTING RENDER to {filepath} ===")
    
    render_start = time.time()
    bpy.ops.render.render(animation=True)
    render_time = time.time() - render_start
    
    print(f"=== RENDER COMPLETE in {render_time/60:.1f} minutes ===")
    
    try:
        bpy.ops.ptcache.free_bake_all()
        print(f"Freed physics cache for {anim_type}")
    except Exception as e:
        print(f"Cache free warning: {e}")
        
    print(f"Rendered animation: {filepath}")
    
    return filepath

if __name__ == "__main__":
    # Render with all patterns
    for pattern in [PatternType.DOTS, PatternType.STRIPES, PatternType.BARCODE, PatternType.WIREFRAME]:
        clear_scene()  # Clear scene first
        
        # Import fresh object for each pattern
        obj = import_mesh(r"C:\Users\Ria\Downloads\Stanford Bunny - 3731\files\bunny.stl")
        set_active(obj)
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

        # Render with this pattern
        render_360_with_pattern(obj, BASE_RUN_DIR, pattern)
