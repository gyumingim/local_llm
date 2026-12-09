# Bisuh mascot v2: soft inflated vinyl pompom, Cycles render, transparent bg.
# usage: blender -b --python build3d.py -- <job.json>
import bpy, bmesh, sys, json, math, os, time, traceback
import numpy as np
from mathutils import Vector, Euler, Matrix

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
JOB = json.load(open(args[0], encoding="utf-8"))
LOG = open(JOB["log"], "a", encoding="utf-8")
def log(*a):
    LOG.write(time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a) + "\n"); LOG.flush()

def srgb2lin(h):
    h = h.lstrip("#"); c = [int(h[i:i+2], 16) / 255 for i in (0, 2, 4)]
    return tuple(((x / 12.92) if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4) for x in c) + (1.0,)

P = JOB.get("params", {})
COLORS = {"mint": P.get("mint", "#2fd39f"), "blue": P.get("blue", "#3d9bff"), "cream": P.get("cream", "#ffd9b8"), "coral": P.get("coral", "#ff7a6b")}
ZS = 1.03  # body z scale
R = 1.0
EL = math.radians(P.get("cam_el", 8))
EYE_X, EYE_Z = P.get("eye_x", 0.25), P.get("eye_z", 0.12)
EYE_W, EYE_H, EYE_D = P.get("eye_w", 0.115), P.get("eye_h", 0.215), 0.09
LOBES = P.get("lobes", 9); LOBE_A = P.get("lobe_a", 0.085)
SAMPLES = P.get("samples", 48)

def make_scene(size):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    cy = sc.cycles
    dev = "CPU"
    try:
        pr = bpy.context.preferences.addons["cycles"].preferences
        for kind in ("OPTIX", "CUDA", "HIP", "ONEAPI"):
            try:
                pr.compute_device_type = kind; pr.get_devices()
                ds = [d for d in pr.devices if d.type == kind]
                if ds:
                    for d in pr.devices: d.use = d.type == kind
                    dev = kind; break
            except Exception:
                pass
    except Exception as ex:
        log("gpu probe fail", ex)
    cy.device = "GPU" if dev != "CPU" else "CPU"
    cy.samples = SAMPLES; cy.use_denoising = True
    try: cy.denoiser = "OPENIMAGEDENOISE"
    except Exception: pass
    cy.use_adaptive_sampling = True
    cy.max_bounces = 6
    sc.render.resolution_x = sc.render.resolution_y = size
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = True
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    try:
        sc.view_settings.view_transform = P.get("vt", "AgX")
        sc.view_settings.look = P.get("look", "AgX - Medium High Contrast")
        sc.view_settings.exposure = P.get("exposure", 0.0)
    except Exception as ex:
        log("look fail", ex)
        try: sc.view_settings.view_transform = "Filmic"; sc.view_settings.look = "Medium High Contrast"
        except Exception: pass
    w = bpy.data.worlds.new("W"); w.use_nodes = True
    bg = w.node_tree.nodes.get("Background")
    bg.inputs[0].default_value = (0.9, 0.95, 1.0, 1); bg.inputs[1].default_value = P.get("world", 0.35)
    sc.world = w
    return sc, dev

def principled(name, col, rough, **kw):
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = m.node_tree.nodes.get("Principled BSDF")
    b.inputs["Base Color"].default_value = col
    b.inputs["Roughness"].default_value = rough
    for k, v in kw.items():
        try: b.inputs[k].default_value = v
        except Exception as ex: log("input fail", k, ex)
    return m

def emissive(name, rgb, s=1.0):
    m = bpy.data.materials.new(name); m.use_nodes = True
    nt = m.node_tree
    for x in list(nt.nodes): nt.nodes.remove(x)
    o = nt.nodes.new("ShaderNodeOutputMaterial"); e = nt.nodes.new("ShaderNodeEmission")
    e.inputs[0].default_value = rgb; e.inputs[1].default_value = s
    nt.links.new(e.outputs[0], o.inputs[0]); return m

def make_body(color):
    bm = bmesh.new(); bmesh.ops.create_icosphere(bm, subdivisions=6, radius=R)
    me = bpy.data.meshes.new("Body"); bm.to_mesh(me); bm.free()
    co = np.zeros(len(me.vertices) * 3); me.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
    nrm = co / np.linalg.norm(co, axis=1, keepdims=True)
    v = np.array([0, -math.cos(EL), math.sin(EL)])
    u1 = np.array([1.0, 0, 0]); u2 = np.cross(v, u1); u2 /= np.linalg.norm(u2)
    e = nrm @ v
    phi = np.arctan2(nrm @ u2, nrm @ u1)
    rng = np.random.default_rng(11)
    off = np.zeros(LOBES); amp = np.ones(LOBES)
    # sum of soft lobes around the silhouette (smooth, puffy)
    disp = np.zeros(len(nrm))
    for k in range(LOBES):
        c = 2 * math.pi * (k + off[k]) / LOBES + math.pi / 2
        d = (phi - c + math.pi) % (2 * math.pi) - math.pi
        disp = np.maximum(disp, amp[k] * np.cos(np.clip(d * LOBES / 2, -math.pi / 2, math.pi / 2)) ** 2)
    ring = np.exp(-(e / 0.6) ** 2) * np.clip(1 - e * e, 0, 1) ** 2
    r = R + LOBE_A * disp * ring
    newco = nrm * r[:, None]
    newco[:, 2] *= 1.03
    newco[:, 2] = np.where(newco[:, 2] < -0.72, -0.72 + (newco[:, 2] + 0.72) * 0.45, newco[:, 2])
    me.vertices.foreach_set("co", newco.ravel()); me.update()
    for p in me.polygons: p.use_smooth = True
    ob = bpy.data.objects.new("Body", me); bpy.context.scene.collection.objects.link(ob)
    ob.data.materials.append(principled("Vinyl", srgb2lin(color), P.get("rough", 0.55),
        **{"Subsurface Weight": P.get("sss", 0.12), "Subsurface Scale": 0.05,
           "Sheen Weight": P.get("sheen", 0.25), "Specular IOR Level": 0.4}))
    tex = bpy.data.textures.new("Jig", "CLOUDS"); tex.noise_scale = 1.3; tex.noise_depth = 0
    emp = bpy.data.objects.new("JigCtl", None); bpy.context.scene.collection.objects.link(emp)
    dm = ob.modifiers.new("Jiggle", "DISPLACE"); dm.texture = tex; dm.texture_coords = "OBJECT"
    dm.texture_coords_object = emp; dm.strength = 0.0; dm.mid_level = 0.5
    return ob, emp, dm

def uv_sphere(name, seg=48):
    bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=seg // 2, radius=1.0)
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    for p in me.polygons: p.use_smooth = True
    ob = bpy.data.objects.new(name, me); bpy.context.scene.collection.objects.link(ob); return ob

def tube(name, pts, width=0.03):
    cu = bpy.data.curves.new(name, "CURVE"); cu.dimensions = "3D"
    cu.bevel_depth = width; cu.bevel_resolution = 8; cu.use_fill_caps = True
    sp = cu.splines.new("POLY"); sp.points.add(len(pts) - 1)
    for i, (x, z) in enumerate(pts): sp.points[i].co = (x, 0, z, 1)
    ob = bpy.data.objects.new(name, cu); bpy.context.scene.collection.objects.link(ob); return ob

def surf_y(x, z):  # front surface y of base sphere at (x,z)
    return -math.sqrt(max(0.0, R * R - x * x - (z / 0.95) ** 2))

def make_face(body):
    gloss = principled("Gloss", (0.004, 0.004, 0.005, 1), 0.15, **{"Coat Weight": 0.6, "Coat Roughness": 0.05})
    white = emissive("Catch", (1, 1, 1, 1), 3.0)
    face = {}
    for side, sx in (("L", -1), ("R", 1)):
        e = uv_sphere("Eye" + side); e.data.materials.append(gloss); e.parent = body; face["eye" + side] = e
        c = uv_sphere("Catch" + side, 24); c.data.materials.append(white); c.parent = e
        c.location = (0.48, -0.78, 0.45); face["catch" + side] = c
        n = 32
        hap = [((i / n - 0.5) * 0.30, 0.07 - ((i / n - 0.5) * 2) ** 2 * 0.12) for i in range(n + 1)]
        a = tube("Hap" + side, hap); a.data.materials.append(gloss); a.parent = body; face["hap" + side] = a
        slp = [((i / n - 0.5) * 0.30, -0.05 + ((i / n - 0.5) * 2) ** 2 * 0.08) for i in range(n + 1)]
        s = tube("Slp" + side, slp); s.data.materials.append(gloss); s.parent = body; face["slp" + side] = s
    bpy.ops.mesh.primitive_torus_add(major_radius=0.065, minor_radius=0.026, major_segments=48, minor_segments=16)
    mo = bpy.context.active_object; mo.name = "Mouth"
    for p in mo.data.polygons: p.use_smooth = True
    mz = EYE_Z - 0.3; mo.location = (0, surf_y(0, mz) - 0.01, mz)
    mo.rotation_euler = (math.pi / 2 - math.atan2(mz, 1.0), 0, 0); mo.scale = (0.85, 1, 1.1)
    mo.parent = body; mo.data.materials.append(gloss); face["mouth"] = mo
    return face

def place_eye(ob, x, z, w, h, d=EYE_D, sink=0.035):
    y = surf_y(x, z)
    nvec = Vector((x, y, z / 0.95)).normalized()
    ob.location = Vector((x, y, z)) - nvec * sink + nvec * 0.0
    yaw = math.atan2(nvec.x, -nvec.y); pitch = math.asin(max(-1, min(1, nvec.z)))
    ob.rotation_euler = Euler((-pitch, 0, yaw), "XYZ")
    ob.scale = (w, d, h)

def place_arc(ob, x, z):
    y = surf_y(x, z); nvec = Vector((x, y, z / 0.95)).normalized()
    ob.location = Vector((x, y, z)) + nvec * 0.01
    ob.rotation_euler = Euler((-math.asin(nvec.z), 0, math.atan2(nvec.x, -nvec.y)), "XYZ")

def make_rig():
    sc = bpy.context.scene
    cam_d = bpy.data.cameras.new("Cam"); cam_d.type = "ORTHO"; cam_d.ortho_scale = 3.25
    cam = bpy.data.objects.new("Cam", cam_d); sc.collection.objects.link(cam)
    tgt = Vector((0, 0, 0.12))
    cam.location = tgt + Vector((0, -10 * math.cos(EL), 10 * math.sin(EL)))
    cam.rotation_euler = (tgt - cam.location).to_track_quat("-Z", "Y").to_euler()
    sc.camera = cam
    def area(name, loc, size, energy, col=(1, 1, 1), shadow=True):
        d = bpy.data.lights.new(name, "AREA"); d.shape = "DISK"; d.size = size; d.energy = energy; d.color = col
        try: d.use_shadow = shadow
        except Exception: pass
        o = bpy.data.objects.new(name, d); sc.collection.objects.link(o); o.location = loc
        o.rotation_euler = (Vector((0, 0, 0)) - Vector(loc)).to_track_quat("-Z", "Y").to_euler(); return o
    area("Key", (-0.8, -2.4, 6.5), 7.0, P.get("key", 900))
    area("Fill", (4.5, -4.0, 0.5), 5.0, P.get("fill", 250), (0.95, 0.97, 1.0), False)
    area("Rim", (2.0, 4.0, 3.5), 3.0, P.get("rim", 300), shadow=False)
    bpy.ops.mesh.primitive_plane_add(size=12, location=(0, 0, -0.745))
    pl = bpy.context.active_object; pl.is_shadow_catcher = True
    return pl

def smooth(x): return x * x * (3 - 2 * x)

def pose(state, t):
    loc_z, sx, sz, roll, lx = 0.0, 1.0, 1.0, 0.0, 0.0
    eye_off = (0.0, 0.0); eye_s = (1.0, 1.0); show = "eyes"; mouth = False; jig = 0.0
    if state in ("idle", "icon"):
        s = math.sin(2 * math.pi * t)
        sz = 1 + 0.03 * s; sx = 1 - 0.015 * s; loc_z = 0.015 * s
        b = math.sin(math.pi * (t - 0.62) / 0.1) if 0.62 < t < 0.72 else 0.0
        eye_s = (1.0, 1 - 0.92 * b); jig = 0.01
        if state == "icon": sz, sx, loc_z, eye_s, jig = 1, 1, 0, (1, 1), 0
    elif state == "thinking":
        s = math.sin(2 * math.pi * t)
        roll = math.radians(5) * s; lx = 0.03 * s
        sz = 1 + 0.015 * math.sin(4 * math.pi * t)
        eye_off = (0.06 + 0.012 * s, 0.07 + 0.01 * math.cos(2 * math.pi * t)); eye_s = (0.92, 0.92); jig = 0.01
    elif state == "happy":
        h = 0.0
        if 0.18 <= t < 0.78:
            u = (t - 0.18) / 0.6; h = 0.4 * math.sin(math.pi * u); vel = math.cos(math.pi * u)
            sz = 1 + 0.1 * abs(vel) ** 1.5 * (1 if u < 0.5 else 0.8); sx = 1 / math.sqrt(sz)
        elif t < 0.18:
            k = smooth(t / 0.18); sz = 1 - 0.13 * k; sx = 1 + 0.07 * k
        else:
            u = (t - 0.78) / 0.22
            k = math.exp(-4 * u) * math.cos(2.5 * math.pi * u) * (1 - smooth(u) ** 3)
            sz = 1 - 0.15 * k; sx = 1 + 0.08 * k
        loc_z = h; show = "hap"; jig = 0.02
    elif state == "alarm":
        w = math.sin(2 * math.pi * 4 * t)
        roll = math.radians(7) * w; lx = 0.05 * math.sin(2 * math.pi * 4 * t + 0.6)
        sz = 1.04 + 0.02 * math.sin(2 * math.pi * 8 * t); sx = 1 / math.sqrt(sz)
        eye_s = (1.25, 1.12); mouth = True; jig = 0.02
    elif state == "sleep":
        s = math.sin(2 * math.pi * t)
        sz = 1 + 0.045 * s; sx = 1 - 0.022 * s; loc_z = 0.008 * s
        show = "slp"; jig = 0.006
    g = dict(g_x=0.0, g_y=0.0, g_z=0.0, g_roll=0.0)
    if state == "happy" and 0.18 <= t < 0.78:
        u = (t - 0.18) / 0.6; g["g_z"] = 0.045 * math.sin(math.pi * min(1, u * 1.15)) ** 2
    elif state == "happy" and t >= 0.78:
        u = (t - 0.78) / 0.22; g["g_z"] = -0.02 * math.exp(-5 * u) * math.sin(math.pi * u * 2) * (1 - u)
    elif state == "alarm":
        g["g_roll"] = math.radians(3) * math.sin(2 * math.pi * 4 * t + 1.2); g["g_z"] = 0.012 * math.sin(2 * math.pi * 8 * t)
    elif state == "sleep":
        g["g_z"] = -0.07 + 0.008 * math.sin(2 * math.pi * t - 0.6); g["g_y"] = -0.012
    m = dict(m_z=0.0, m_pop=0.0, m_roll=0.0)
    if state == "happy":
        if 0.18 <= t < 0.78:
            u = (t - 0.18) / 0.6; m["m_z"] = 0.05 * math.sin(math.pi * min(1, u * 1.1)) ** 2
        elif t >= 0.78:
            u = (t - 0.78) / 0.22; m["m_z"] = -0.025 * math.sin(2 * math.pi * u) * (1 - u)
    elif state == "alarm":
        if t < 0.2: m["m_pop"] = 0.11 * math.sin(math.pi * t / 0.2 * 0.5)
        else:
            u = (t - 0.2) / 0.8; m["m_pop"] = 0.11 * math.exp(-5 * u) * math.cos(3 * math.pi * u) * (1 - u)
        m["m_roll"] = math.radians(4) * math.sin(2 * math.pi * 4 * t)
    elif state == "sleep":
        m["m_z"] = -0.21 + 0.01 * math.sin(2 * math.pi * t - 0.6); m["m_roll"] = math.radians(16); m["m_pop"] = 0.03
    elif state == "thinking":
        m["m_glint"] = -1.2 + 2.4 * ((t * 1.0) % 1.0)
    g.update(m)
    if state == "thinking": eye_off = (eye_off[0] * P.get("think_k", 1.0), eye_off[1] * P.get("think_k", 1.0))
    return dict(loc_z=loc_z, sx=sx, sz=sz, roll=roll, lx=lx, eye_off=eye_off, eye_s=eye_s, show=show, mouth=mouth, jig=jig, **g)

GL_R, GL_GAP, GL_T = P.get("gl_r", 0.27), P.get("gl_gap", 0.10), 0.034

def on_shell(p, gap):
    """project body-local point onto the (squashed) sphere shell + gap"""
    d = Vector((p.x, p.y, p.z / ZS)).normalized() * (R + gap)
    return Vector((d.x, d.y, d.z * ZS))

def eye_frame(x, z):
    c = Vector((x, -math.sqrt(max(0, 1 - x * x - (z / ZS) ** 2)), z))
    n = Vector((c.x, c.y, c.z / ZS)).normalized()
    t1 = Vector((0, 0, 1)).cross(n).normalized() * -1  # points +x roughly
    if t1.x < 0: t1 = -t1
    t2 = n.cross(t1).normalized()
    if t2.z < 0: t2 = -t2
    return c, n, t1, t2

def poly_tube(name, pts, mat, width, closed=False, parent=None):
    cu = bpy.data.curves.new(name, "CURVE"); cu.dimensions = "3D"
    cu.bevel_depth = width; cu.bevel_resolution = 6; cu.use_fill_caps = True
    sp = cu.splines.new("POLY"); sp.points.add(len(pts) - 1); sp.use_cyclic_u = closed
    for i, q in enumerate(pts): sp.points[i].co = (q.x, q.y, q.z, 1)
    ob = bpy.data.objects.new(name, cu); bpy.context.scene.collection.objects.link(ob)
    cu.materials.append(mat); ob.parent = parent; return ob

def frame_material(kind):
    if kind == "tortoise":
        m = principled("Tortoise", (0.1, 0.04, 0.01, 1), 0.2, **{"Coat Weight": 1.0, "Coat Roughness": 0.03})
        nt = m.node_tree; b = nt.nodes.get("Principled BSDF")
        tc = nt.nodes.new("ShaderNodeTexCoord"); nz = nt.nodes.new("ShaderNodeTexNoise")
        nz.inputs["Scale"].default_value = 9.0; nz.inputs["Detail"].default_value = 3.0
        rp = nt.nodes.new("ShaderNodeValToRGB"); el = rp.color_ramp.elements
        el[0].position = 0.42; el[0].color = srgb2lin("#2a1206"); el[1].position = 0.62; el[1].color = srgb2lin("#b0641f")
        nt.links.new(tc.outputs["Object"], nz.inputs["Vector"]); nt.links.new(nz.outputs["Fac"], rp.inputs[0])
        nt.links.new(rp.outputs[0], b.inputs["Base Color"])
        return m
    if kind == "gold":
        return principled("Gold", srgb2lin(P.get("gold", "#d4a537")), P.get("gold_rough", 0.25), **{"Metallic": 1.0})
    return principled("FrameDark", srgb2lin("#1a1a1a"), 0.22, **{"Coat Weight": 1.0, "Coat Roughness": 0.03})

def lens_material():
    m = bpy.data.materials.new("Lens"); m.use_nodes = True
    nt = m.node_tree
    for x in list(nt.nodes): nt.nodes.remove(x)
    o = nt.nodes.new("ShaderNodeOutputMaterial"); mx = nt.nodes.new("ShaderNodeMixShader")
    tr = nt.nodes.new("ShaderNodeBsdfTransparent"); gl = nt.nodes.new("ShaderNodeBsdfGlossy")
    gl.inputs["Roughness"].default_value = 0.03
    lw = nt.nodes.new("ShaderNodeLayerWeight"); lw.inputs[0].default_value = 0.25
    mr = nt.nodes.new("ShaderNodeMapRange"); mr.inputs[3].default_value = 0.015; mr.inputs[4].default_value = 0.14
    nt.links.new(lw.outputs["Fresnel"], mr.inputs[0]); nt.links.new(mr.outputs[0], mx.inputs[0])
    nt.links.new(tr.outputs[0], mx.inputs[1]); nt.links.new(gl.outputs[0], mx.inputs[2]); nt.links.new(mx.outputs[0], o.inputs[0])
    return m

def streak_material():
    m = bpy.data.materials.new("Streak"); m.use_nodes = True
    nt = m.node_tree
    for x in list(nt.nodes): nt.nodes.remove(x)
    o = nt.nodes.new("ShaderNodeOutputMaterial"); mx = nt.nodes.new("ShaderNodeMixShader")
    tr = nt.nodes.new("ShaderNodeBsdfTransparent"); em = nt.nodes.new("ShaderNodeEmission")
    em.inputs[0].default_value = (1, 1, 1, 1); em.inputs[1].default_value = 1.0
    mx.inputs[0].default_value = 0.55
    nt.links.new(tr.outputs[0], mx.inputs[1]); nt.links.new(em.outputs[0], mx.inputs[2]); nt.links.new(mx.outputs[0], o.inputs[0])
    return m

def make_glasses(body, kind):
    rigE = bpy.data.objects.new("GlassRig", None); bpy.context.scene.collection.objects.link(rigE); rigE.parent = body
    fm = frame_material(kind); lm = lens_material(); sm = streak_material()
    N = 72; inner = {}; outer = {}
    for side, sx in (("L", -1), ("R", 1)):
        c, n, t1, t2 = eye_frame(sx * EYE_X, EYE_Z)
        ring = [on_shell(c + GL_R * (math.cos(2 * math.pi * i / N) * t1 + math.sin(2 * math.pi * i / N) * t2), GL_GAP) for i in range(N)]
        poly_tube("Ring" + side, ring, fm, GL_T, closed=True, parent=rigE)
        inner[side] = on_shell(c - sx * GL_R * t1, GL_GAP); outer[side] = (c, t1, t2, sx)
        # lens: curved disc (fan)
        me = bpy.data.meshes.new("Lens" + side); bm = bmesh.new()
        ctr = bm.verts.new(on_shell(c, GL_GAP - 0.012))
        rim = [bm.verts.new(on_shell(c + (GL_R - 0.005) * (math.cos(2 * math.pi * i / N) * t1 + math.sin(2 * math.pi * i / N) * t2), GL_GAP - 0.012)) for i in range(N)]
        for i in range(N): bm.faces.new((ctr, rim[i], rim[(i + 1) % N]))
        bm.to_mesh(me); bm.free()
        for f in me.polygons: f.use_smooth = True
        lo = bpy.data.objects.new("Lens" + side, me); bpy.context.scene.collection.objects.link(lo)
        me.materials.append(lm); lo.parent = rigE
        try: lo.visible_shadow = False
        except Exception: pass
        # reflection streak (diagonal, upper-left of lens)
        a = c + GL_R * (-0.55 * t1 + 0.15 * t2); b = c + GL_R * (-0.1 * t1 + 0.6 * t2)
        st = [on_shell(a + (b - a) * (k / 8), GL_GAP - 0.006) for k in range(9)]
        so = poly_tube("Streak" + side, st, sm, 0.011, parent=rigE)
        try: so.visible_shadow = False
        except Exception: pass
        # temple stub: from outer edge back around the side, sinking into the body
        o0 = c + sx * GL_R * t1
        tp = []
        for k in range(10):
            u = k / 9
            q = Vector((o0.x + sx * 0.16 * u, o0.y + 0.5 * u, o0.z + 0.02 * u))
            tp.append(on_shell(q, GL_GAP * (1 - u) ** 1.3 - 0.04 * u))
        poly_tube("Temple" + side, tp, fm, GL_T * 0.9, parent=rigE)
    # bridge: slight upward arch between inner ring points
    A, B = inner["L"], inner["R"]
    br = [on_shell(A + (B - A) * (k / 10) + Vector((0, 0, 0.035 * math.sin(math.pi * k / 10))), GL_GAP + 0.005) for k in range(11)]
    poly_tube("Bridge", br, fm, GL_T * 0.85, parent=rigE)
    return rigE

MONO_R, MONO_SIDE, MONO_MAG = P.get("mono_r", 0.38), -1, P.get("mono_mag", 1.1)

def ring_pts(c, t1, t2, r, gap, N=72, a0=0.0):
    return [on_shell(c + r * (math.cos(a0 + 2 * math.pi * i / N) * t1 + math.sin(a0 + 2 * math.pi * i / N) * t2), gap) for i in range(N)]

def make_monocle(body):
    rigE = bpy.data.objects.new("MonoRig", None); bpy.context.scene.collection.objects.link(rigE); rigE.parent = body
    fm = frame_material(P.get("mono_frame", "gold")); lm = lens_material(); sm = streak_material()
    chm = frame_material(P.get("mono_frame", "gold"))
    c, n, t1, t2 = eye_frame(MONO_SIDE * EYE_X, EYE_Z)
    poly_tube("MonoRing", ring_pts(c, t1, t2, MONO_R, GL_GAP), fm, GL_T, closed=True, parent=rigE)
    N = 72
    me = bpy.data.meshes.new("MonoLens"); bm = bmesh.new()
    ctr = bm.verts.new(on_shell(c, GL_GAP - 0.012))
    rim = [bm.verts.new(q) for q in ring_pts(c, t1, t2, MONO_R - 0.005, GL_GAP - 0.012)]
    for i in range(N): bm.faces.new((ctr, rim[i], rim[(i + 1) % N]))
    bm.to_mesh(me); bm.free()
    for f in me.polygons: f.use_smooth = True
    lo = bpy.data.objects.new("MonoLens", me); bpy.context.scene.collection.objects.link(lo); me.materials.append(lm); lo.parent = rigE
    try: lo.visible_shadow = False
    except Exception: pass
    st = poly_tube("MonoStreak", [c] * 9, sm, 0.013, parent=rigE)
    try: st.visible_shadow = False
    except Exception: pass
    # chain anchor: lower-outer point on ring (body-local, before rig transform)
    ang = math.radians(-125 if MONO_SIDE < 0 else -55)
    anchor = on_shell(c + MONO_R * (math.cos(ang) * t1 + math.sin(ang) * t2), GL_GAP)
    ch = poly_tube("Chain", [anchor] * 24, chm, 0.013, parent=body)
    try: ch.visible_shadow = True
    except Exception: pass
    return dict(rig=rigE, c=c, n=n, t1=t1, t2=t2, streak=st, chain=ch, anchor=anchor)

def set_spline(ob, pts):
    sp = ob.data.splines[0]
    for i, q in enumerate(pts): sp.points[i].co = (q.x, q.y, q.z, 1)

def update_monocle(M, Q, Qp):
    c, n, t1, t2 = M["c"], M["n"], M["t1"], M["t2"]
    # rig transform: rotate about ring center around its normal, then offset
    rot = Matrix.Rotation(Q.get("m_roll", 0.0), 4, n)
    off = Vector((0, 0, Q.get("m_z", 0.0))) - n * Q.get("m_pop", 0.0) * -1
    Mx = Matrix.Translation(off) @ Matrix.Translation(c) @ rot @ Matrix.Translation(-c)
    M["rig"].matrix_basis = Mx
    # streak (moving glint in thinking)
    g = Q.get("m_glint", None)
    if g is None:
        a = c + MONO_R * (-0.6 * t1 + 0.12 * t2); b = c + MONO_R * (-0.15 * t1 + 0.62 * t2)
    else:
        k = g  # -1..1 sweep
        a = c + MONO_R * ((-0.5 + k) * t1 + (-0.25 + k * 0.2) * t2); b = c + MONO_R * ((-0.05 + k) * t1 + (0.45 + k * 0.2) * t2)
    pts = []
    for i in range(9):
        q = a + (b - a) * (i / 8)
        d = q - c; d = d - n * d.dot(n)
        if d.length > MONO_R * 0.93: q = c + d.normalized() * MONO_R * 0.93
        pts.append(on_shell(q, GL_GAP - 0.006))
    set_spline(M["streak"], pts)
    M["streak"].hide_render = g is not None and abs(g) > 0.95
    # chain: from (moved) anchor down along the body side, with lag
    A = Mx @ M["anchor"]
    lag = Vector((Qp["lx"] - Q["lx"], 0, Qp["loc_z"] - Q["loc_z"])) * 2.2
    lag.x += (Qp["roll"] - Q["roll"]) * 1.2
    sd = MONO_SIDE
    sway = lag
    E = Vector((A.x + sd * 0.62, A.y + 0.55, A.z - 0.12))
    pts = []
    for i in range(24):
        u = i / 23
        q = A + (E - A) * u
        sag = math.sin(math.pi * u)
        q += Vector((sd * 0.05 * sag, 0, -0.36 * (math.cosh(1.6 * (u - 0.5)) - math.cosh(0.8)) / (1 - math.cosh(0.8)) * -1 if False else -0.36 * sag))
        q += sway * sag * 1.4
        gap = 0.032 + (A - on_shell(A, 0)).length * (1 - u) ** 4
        pts.append(on_shell(q, gap) if u > 0 else A)
    set_spline(M["chain"], pts)

def apply(rig, Q, t):
    body, emp, dm, face = rig["body"], rig["emp"], rig["dm"], rig["face"]
    base = 0.745
    body.scale = (Q["sx"], Q["sx"], Q["sz"])
    body.location = (Q["lx"], 0, base * (Q["sz"] - 1) + Q["loc_z"])
    body.rotation_euler = (0, Q["roll"], 0)
    emp.location = (0.3 * math.cos(2 * math.pi * t), 0.3 * math.sin(2 * math.pi * t), 0)
    dm.strength = Q["jig"]
    eyes = Q["show"] == "eyes"
    for side, sx in (("L", -1), ("R", 1)):
        e = face["eye" + side]; e.hide_render = not eyes; face["catch" + side].hide_render = not eyes
        place_eye(e, sx * EYE_X + Q["eye_off"][0], EYE_Z + Q["eye_off"][1],
                  EYE_W * Q["eye_s"][0], max(0.012, EYE_H * Q["eye_s"][1]))
        cr = 0.03; c = face["catch" + side]
        c.scale = (cr / e.scale[0], cr / e.scale[1], cr / max(e.scale[2], 0.03))
        c.hide_render = (not eyes) or e.scale[2] < 0.06
        for k, dz in (("hap", 0.0), ("slp", -0.03)):
            o = face[k + side]; o.hide_render = Q["show"] != k
            place_arc(o, sx * EYE_X, EYE_Z + dz)
    face["mouth"].hide_render = not Q["mouth"]
    M = rig.get("mono")
    if M is not None:
        update_monocle(M, Q, rig["prev"])
        e = face["eye" + ("L" if MONO_SIDE < 0 else "R")]
        if e.scale[2] > 0.05:
            sc = e.scale.copy(); k = MONO_MAG
            cap = (MONO_R - GL_T) * (0.74 if Q.get("mouth") else 0.86)
            if sc[2] * k > cap: k = cap / sc[2]
            e.scale = (sc[0] * k, sc[1], sc[2] * k)
            cc = face["catch" + ("L" if MONO_SIDE < 0 else "R")]; cr = 0.03
            cc.scale = (cr / e.scale[0], cr / e.scale[1], cr / e.scale[2])
    g = rig.get("glasses")
    if g is not None:
        g.location = (Q.get("g_x", 0), Q.get("g_y", 0), Q.get("g_z", 0)); g.rotation_euler = (0, Q.get("g_roll", 0), 0)

def build(color, size):
    sc, dev = make_scene(size)
    body, emp, dm = make_body(COLORS[color])
    face = make_face(body)
    gk = JOB_GLASSES[0]
    glasses = make_glasses(body, gk) if gk and gk != "monocle" else None
    mono = make_monocle(body) if gk == "monocle" else None
    make_rig()
    return dict(body=body, emp=emp, dm=dm, face=face, glasses=glasses, mono=mono), dev

JOB_GLASSES = [None]
try:
    t0 = time.time()
    for job in JOB["renders"]:
        JOB_GLASSES[0] = job.get("glasses")
        rig, dev = build(job["color"], job["size"])
        st = job["state"]; n = job.get("frames", 1)
        os.makedirs(job["out"], exist_ok=True)
        for f in range(n):
            t = f / n
            rig["prev"] = pose(st, (t - 2.0 / n) % 1.0)
            apply(rig, pose(st, t), t)
            bpy.context.scene.render.filepath = os.path.join(job["out"], f"{f:03d}.png")
            bpy.ops.render.render(write_still=True)
        log("done", dev, job["color"], st, job["size"], n, "frames", round(time.time() - t0, 1), "s")
    log("ALLDONE")
except Exception:
    log("ERROR", traceback.format_exc()); log("ALLDONE")
