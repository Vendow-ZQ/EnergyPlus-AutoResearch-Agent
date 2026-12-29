# frozen_string_literal: true
require 'json'
require 'openstudio'

input, output, request, result = ARGV
begin
  args = JSON.parse(File.read(request))
  model = OpenStudio::Model::Model.load(OpenStudio::Path.new(input)).get
  whole = args.key?('windows')
  windows = model.getSubSurfaces.to_h { |w| [w.handle.to_s, w] }
  shades = model.getShadingSurfaces.to_h { |s| [s.handle.to_s, s] }
  receipts = args.fetch('windows', [args]).map do |args|
    window = windows[args.fetch('object_id')]
    raise 'The target window is missing' unless window && window.surface.is_initialized
    parent = window.surface.get
    raise 'The target facade changed' unless parent.nameString == args.fetch('parent') && parent.outsideBoundaryCondition == 'Outdoors'
    points = OpenStudio::Point3dVector.new
    args.fetch('vertices').each do |x, y, z|
      if args['replace']
        a, b, c, angle = args['replace'].fetch('origin')
        t = angle * Math::PI / 180
        x, y, z = (x-a)*Math.cos(t)-(y-b)*Math.sin(t), (x-a)*Math.sin(t)+(y-b)*Math.cos(t), z-c
      end
      points << OpenStudio::Point3d.new(x, y, z)
    end
    if (old = args['replace'])
      shade = shades.fetch(old.fetch('object_id'))
      raise 'Existing shade changed' unless shade.nameString == old['name']
      raise 'Cannot resize existing shade' unless shade.setVertices(points)
      next({shade: shade.nameString, space: parent.space.get.nameString})
    end
    part = args.fetch('part', 'overhang')
    group = OpenStudio::Model::ShadingSurfaceGroup.new(model)
    group.setName("#{window.nameString} #{part} group")
    # Space shading can be exported against an unrelated face (even the roof).
    if whole
      raise 'Cannot assign building shading' unless group.setShadingSurfaceType('Building')
    else
      raise 'Cannot attach overhang to its space' unless group.setSpace(parent.space.get)
    end
    shade = OpenStudio::Model::ShadingSurface.new(points, model)
    shade.setName("#{window.nameString} #{part}")
    raise 'Cannot assign the shade group' unless shade.setShadingSurfaceGroup(group)
    {shade: shade.nameString, space: parent.space.get.nameString}
  end
  raise 'Could not save shading candidate' unless model.save(OpenStudio::Path.new(output), true)
  File.write(result, JSON.generate(args.key?('windows') ? {windows: receipts} : receipts.first))
rescue StandardError => error
  File.write(result, JSON.generate(error: error.message))
end
