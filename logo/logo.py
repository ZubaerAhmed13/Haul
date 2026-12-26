import bpy, sys, math
what, out, size = sys.argv[-3], sys.argv[-2], int(sys.argv[-1])
bpy.ops.wm.read_factory_settings(use_empty=True)
S = bpy.context.scene
def mat(name, c, rough=.28, coat=.6):
    m = bpy.data.materials.new(name); m.use_nodes = True; b = m.node_tree.nodes['Principled BSDF']
    lin = lambda x: (x/255/12.92 if x/255 <= .04045 else ((x/255+.055)/1.055)**2.4)
    b.inputs['Base Color'].default_value = (*[lin(x) for x in c], 1); b.inputs['Roughness'].default_value = rough
    if 'Coat Weight' in b.inputs: b.inputs['Coat Weight'].default_value = coat; b.inputs['Coat Roughness'].default_value = .12
    return m
BLUE, PINK, ICE = mat('b', (38, 116, 240)), mat('p', (255, 84, 128)), mat('i', (238, 245, 255))
def solid(pts, depth, bevel, m, z=0):
    c = bpy.data.curves.new('c', 'CURVE'); c.dimensions = '2D'; c.fill_mode = 'BOTH'; c.extrude = depth; c.bevel_depth = bevel; c.bevel_resolution = 8; c.offset = -bevel
    s = c.splines.new('POLY'); s.points.add(len(pts)-1); s.use_cyclic_u = True
    for p, (x, y) in zip(s.points, pts): p.co = (x, y, 0, 1)
    o = bpy.data.objects.new('o', c); o.location.z = z; o.data.materials.append(m); S.collection.objects.link(o); return o
def rounded(pts, r, n=8):
    out = []
    for i, p in enumerate(pts):
        a, b = pts[i-1], pts[(i+1) % len(pts)]
        def step(q):
            d = math.dist(p, q); t = min(r, d/2)/d; return (p[0]+(q[0]-p[0])*t, p[1]+(q[1]-p[1])*t)
        s, e = step(a), step(b)
        for k in range(n+1):
            t = k/n; out.append(((1-t)**2*s[0]+2*t*(1-t)*p[0]+t*t*e[0], (1-t)**2*s[1]+2*t*(1-t)*p[1]+t*t*e[1]))
    return out
parts = []
if what == 'icon':
    w, h, g, b = .66, 2.7, 1.16, .5   # pillar, height, gap, crossbar
    L, R, T = -(g/2+w), g/2+w, h/2
    y0, y1 = .42, .42+b
    H = [(L,-T),(L+w,-T),(L+w,y0),(R-w,y0),(R-w,-T),(R,-T),(R,T),(R-w,T),(R-w,y1),(L+w,y1),(L+w,T),(L,T)]
    parts.append(solid(rounded(H, .12), .30, .085, ICE))
    # the load: an arrow that comes down between the legs
    a = [(-.24,1.2),(.24,1.2),(.24,-.42),(.62,-.42),(0,-1.3),(-.62,-.42),(-.24,-.42)]
    parts.append(solid(rounded(a, .1), .17, .06, PINK, .5))
else:
    f = bpy.data.fonts.load('b.ttf')
    for text, m in (('Haul', ICE if what == 'dark' else BLUE),):
        t = bpy.data.curves.new('t', 'FONT'); t.body = text; t.font = f; t.size = 2; t.extrude = .17; t.bevel_depth = .035; t.bevel_resolution = 6; t.offset = -.012; t.space_character = .97
        o = bpy.data.objects.new('t', t); o.data.materials.append(m); S.collection.objects.link(o); parts.append(o)
    bpy.context.view_layer.update(); x = parts[0].dimensions.x
    bpy.ops.mesh.primitive_uv_sphere_add(radius=.2, segments=64, ring_count=32, location=(x+.3, .2, 0)); d = bpy.context.object
    bpy.ops.object.shade_smooth(); d.data.materials.append(PINK); parts.append(d)
    for o in parts: o.location.x -= (x+.5)/2; o.location.y -= .65
root = bpy.data.objects.new('r', None); S.collection.objects.link(root)
for o in parts: o.parent = root
root.rotation_euler = (math.radians(-12), math.radians(17), 0) if what == 'icon' else (math.radians(-16), math.radians(10), 0)
def light(loc, power, size, color=(1,1,1)):
    l = bpy.data.lights.new('l', 'AREA'); l.energy = power; l.size = size; l.color = color; o = bpy.data.objects.new('l', l); o.location = loc; S.collection.objects.link(o)
    import mathutils; o.rotation_euler = (-mathutils.Vector(loc)).to_track_quat('-Z', 'Y').to_euler()
light((-4, 5, 6), 520, 4); light((5, 1, 5), 170, 5, (.75,.86,1)); light((0, -5, 3), 90, 5, (.6,.75,1)); light((3, 4, -4), 260, 3, (.6,.8,1))
W = bpy.data.worlds.new('w'); S.world = W; W.use_nodes = True; W.node_tree.nodes['Background'].inputs[0].default_value = (.55,.68,.9,1); W.node_tree.nodes['Background'].inputs[1].default_value = .55
cam = bpy.data.cameras.new('c'); cam.type = 'PERSP'; cam.lens = 85; co = bpy.data.objects.new('c', cam); co.location = (0, 0, 8.1 if what == 'icon' else 13); S.collection.objects.link(co); S.camera = co
S.render.engine = 'CYCLES'; S.cycles.samples = 96; S.cycles.use_denoising = True; S.cycles.device = 'CPU'
S.render.film_transparent = True; S.view_settings.view_transform = 'Standard'
S.render.resolution_x, S.render.resolution_y = (size, size) if what == 'icon' else (size, int(size*.48))
S.render.image_settings.color_mode = 'RGBA'; S.render.filepath = out; bpy.ops.render.render(write_still=True)
