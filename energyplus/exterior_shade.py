"""Discover vertical exterior windows and build opaque plates in building coordinates."""
from collections import defaultdict
from math import atan2, cos, degrees, dist, isfinite, radians, sin
from pathlib import Path

from .building_scope import building_options, require_coverage
from .catalog import ModelError, read_json
from .envelope import field, linked
from .glazing import exterior_windows
from .inspection import input_path, read_input

LIBRARY = Path(__file__).resolve().parents[1] / "configs/cases/exterior_shade_v1.json"
EPS = 1e-5


def value(obj, key):
    return field(obj, key).get("value")


def frame(space):
    return [value(space, key) or 0.0 for key in ("xorigin", "yorigin", "zorigin", "directionofrelativenorth")]


def transform(p, origin, inverse=False):
    x,y,z = p
    a,b,c,angle = origin
    t = radians(angle)
    if inverse:
        return [(x-a)*cos(t)-(y-b)*sin(t), (x-a)*sin(t)+(y-b)*cos(t), z-c]
    return [a+x*cos(t)+y*sin(t), b-x*sin(t)+y*cos(t), c+z]


def signature(points):
    return tuple(sorted(tuple(round(v,6) for v in p) for p in points))


def rectangle(points, normal, name):
    if len(points) != 4 or not all(isfinite(v) for p in points for v in p):
        raise ModelError(f"Expected a rectangular exterior window: {name}")
    sill,head = min(p[2] for p in points),max(p[2] for p in points)
    u,v = normal
    top = sorted([p for p in points if abs(p[2]-head)<EPS],key=lambda p:p[0]*v-p[1]*u)
    if (len(top)!=2 or head-sill<EPS or dist(*top)<EPS
            or abs((top[0][0]-top[1][0])*u+(top[0][1]-top[1][1])*v)>EPS
            or any(min(dist([x,y,sill],p) for p in points)>EPS for x,y,_ in top)):
        raise ModelError(f"Unsupported non-rectangular window: {name}")
    return top,sill


def inventory(model):
    from .window_shading import vertices, outward
    source,stage = input_path(model,"source")
    if stage != "openstudio_seed" or model.entry.suffix.lower() != ".osw":
        return [],[]
    objects = read_input(source)["objects"]
    index = {o["id"]:o for o in objects}
    members,existing = [],[]
    for obj in objects:
        if obj["type"] == "OS:ShadingSurface":
            group = linked(obj,"shadingsurfacegroupname",index)
            kind = value(group,"shadingsurfacetype")
            if kind == "Site":
                continue
            origin = frame(linked(group,"spacename",index))
            if any(frame(group)) or kind not in ("Space","Building"):
                raise ModelError(f"Unresolved existing shade transform: {obj['name']}")
            existing.append(dict(name=obj["name"],object_id=obj["id"],kind=kind,origin=origin,
                                 points=[transform(p,origin) for p in vertices(obj)],
                                 scheduled=bool(value(obj,"transmittanceschedulename"))))
        if obj["type"] != "OS:SubSurface":
            continue
        typ = value(obj,"subsurfacetype")
        if typ in ("Door","GlassDoor","OverheadDoor"):
            continue
        wall = linked(obj,"surfacename",index)
        if not wall or not value(wall,"outsideboundarycondition"):
            raise ModelError(f"Unresolved window boundary: {obj['name']}")
        if value(wall,"outsideboundarycondition") != "Outdoors":
            continue
        space = linked(wall,"spacename",index)
        zone = linked(space,"thermalzonename",index)
        if not zone or typ not in ("OperableWindow","FixedWindow") or value(wall,"surfacetype") != "Wall":
            raise ModelError(f"Unsupported exterior opening: {obj['name']} ({typ})")
        origin = frame(space)
        normal = outward([transform(p,origin) for p in vertices(wall)])
        points = [transform(p,origin) for p in vertices(obj)]
        top,sill = rectangle(points,normal,obj["name"])
        members.append(dict(name=obj["name"],object_id=obj["id"],zone=zone["name"],parent=wall["name"],
                            parent_id=wall["id"],top_edge=top,sill=sill,origin=origin,
                            outward_xy=list(normal),facade_azimuth_deg=degrees(atan2(*normal))%360))
    if members:
        require_coverage(exterior_windows(source),members,key="name")
        if len({m["name"].casefold() for m in members}) != len(members):
            raise ModelError("Ambiguous exterior window names.")
    return members,existing


def openings(members):
    """Join contiguous panels of equal height; never join across a gap or a corner."""
    groups = defaultdict(list)
    for row in members:
        groups[row["parent"],round(row["sill"],6),round(row["top_edge"][0][2],6)].append(row)
    for group in groups.values():
        u,v = group[0]["outward_xy"]
        def position(p):
            return v*p[0]-u*p[1]
        ends = []
        for row in sorted(group,key=lambda r:min(map(position,r["top_edge"]))):
            left,right = sorted(row["top_edge"],key=position)
            if ends and position(left) < position(ends[-1][1])-EPS:
                raise ModelError(f"Overlapping window panels: {row['name']}")
            if not ends or dist(ends[-1][1],left)>EPS:
                if ends:
                    yield ends
                ends = [(row,left),(row,right)]
            else:
                ends[-1] = (row,right)
        if ends:
            yield ends


def matching_plate(row, edge, existing, side=False):
    """Match an opaque rectangular return by its attachment line, never its name."""
    u,v = row["outward_xy"]
    x,y,z = edge
    width = dist(*row["top_edge"])
    found = []
    for shade in existing:
        coords = [((a-x)*u+(b-y)*v,(a-x)*v-(b-y)*u,c) for a,b,c in shade["points"]]
        if not coords:
            continue
        ds,ts,zs = zip(*coords)
        depth = max(ds)
        if abs(min(ds))>EPS or depth<EPS:
            continue
        if side:
            if max(map(abs,ts))>EPS or min(zs)>=z-EPS or max(zs)<=row["sill"]+EPS:
                continue
            aligned = abs(min(zs)-row["sill"])<EPS and -EPS<=max(zs)-z<=.2+EPS
        else:
            if max(zs)-min(zs)>EPS or not -EPS<=min(zs)-z<=.2+EPS or min(ts)>=width-EPS or max(ts)<=EPS:
                continue
            aligned = abs(min(ts))<EPS and abs(max(ts)-width)<EPS
        span = zs if side else ts
        corners = {(round(d/depth),int(abs(s-max(span))<EPS)) for d,s in zip(ds,span)}
        if (not aligned or len(coords)!=4 or len(corners)!=4 or shade["scheduled"]
                or any(min(abs(d),abs(d-depth))>EPS for d in ds)
                or any(min(abs(s-min(span)),abs(s-max(span)))>EPS for s in span)):
            raise ModelError(f"Ambiguous existing shade at {row['name']}: {shade['name']}")
        found.append(dict(shade,depth=depth))
    if len(found)>1:
        raise ModelError(f"Multiple plates at {row['name']}")
    return found[0] if found else None


def options(model):
    catalog = read_json(LIBRARY)
    members,existing = inventory(model)
    if not members:
        return
    spans = list(openings(members))
    for row in members:
        row["existing"] = {}
        plate = matching_plate(row,row["top_edge"][0],existing)
        if plate:
            row["existing"]["overhang"] = plate
    for ends in spans:
        for i,(row,p) in enumerate(ends):
            plate = matching_plate(row,p,existing,True)
            if plate:
                row["existing"][f"fin{i}"] = plate
    matched = [p["object_id"] for r in members for p in r["existing"].values()]
    if len(set(matched)) != len(matched):
        raise ModelError("An existing plate is shared by multiple openings.")
    for item in building_options("window_shading","全楼固定外遮阳",members,"projection_depth",
                                 catalog["depths_m"],lambda _:None,"m"):
        depth = item["parameter"]["value"]
        item["target"].update(opening_count=len(spans),basis=catalog["basis"],existing_plates=len(matched))
        for form in catalog["forms"]:
            panels = len(members)*form["top"] + 2*len(spans)*form["sides"]
            shade = dict(form,depth_m=depth,surfaces=panels)
            yield dict(item,id=f"shade-{catalog['version']}-{form['id']}-{round(depth*1000)}",
                       parameter=dict(item["parameter"],shade=shade))


def prepare(item):
    from .window_shading import geometry
    members = item["target"]["members"]
    shape = item["parameter"]["shade"]
    depth = shape["depth_m"]
    plates = []
    def add(row,part,points):
        old = row.get("existing",{}).get(part)
        if old:
            x,y,_ = row["top_edge"][0]
            u,v = row["outward_xy"]
            def resize(p):
                a,b,c = p
                move = (depth-old["depth"]) if (a-x)*u+(b-y)*v>EPS else 0
                return [a+move*u,b+move*v,c]
            points = [resize(p) for p in old["points"]]
        plates.append(dict(row,vertices=points,building=not old or old["kind"]=="Building",
                           part=part,depth=depth,replace=old))
    if shape["top"]:
        for row in members:
            add(row,"overhang",geometry(row,depth)["vertices"])
    if shape["sides"]:
        for ends in openings(members):
            for side,(row,point) in enumerate(ends):
                ux,uy = row["outward_xy"]
                x,y,z = point
                sill = row["sill"]
                a,b = x+depth*ux,y+depth*uy
                add(row,f"fin{side}",[point,[x,y,sill],[a,b,sill],[a,b,z]])
    if len({signature(r["vertices"]) for r in plates}) != len(plates) or len(plates)!=shape["surfaces"]:
        raise ModelError("Duplicated or missing exterior shades.")
    return dict(windows=plates, members=members, shade=shape)
