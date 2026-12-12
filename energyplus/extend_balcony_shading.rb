# frozen_string_literal: true
require 'json'
require 'openstudio'

input, output, request, result = ARGV
begin
  args = JSON.parse(File.read(request))
  model = OpenStudio::Model::Model.load(OpenStudio::Path.new(input)).get
  group = model.getShadingSurfaceGroupByName(args.fetch('group')).get
  raise 'Expected building-level balcony slabs' unless group.shadingSurfaceType == 'Building'
  slabs = group.shadingSurfaces.to_h { |shade| [shade.handle.to_s, shade] }
  targets = args.fetch('slabs')
  unless slabs.keys.sort == targets.map { |target| target.fetch('object_id') }.sort
    raise 'Balcony shade coverage differs from the entire registered group'
  end
  edited = targets.map do |target|
    shade = slabs.fetch(target.fetch('object_id'))
    raise 'Balcony slab identity changed' unless shade.nameString == target.fetch('name')
    points = OpenStudio::Point3dVector.new
    target.fetch('edited_vertices').each { |x, y, z| points << OpenStudio::Point3d.new(x, y, z) }
    raise 'OpenStudio rejected balcony geometry' unless shade.setVertices(points)

    {target: shade.nameString}
  end
  raise 'Could not save balcony shading candidate' unless model.save(OpenStudio::Path.new(output), true)
  File.write(result, JSON.generate(slabs: edited))
rescue StandardError => error
  File.write(result, JSON.generate(error: error.message))
end
