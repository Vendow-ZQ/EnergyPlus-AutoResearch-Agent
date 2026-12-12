# frozen_string_literal: true
require 'json'
require 'openstudio'

input, output, request, result = ARGV
begin
  args = JSON.parse(File.read(request))
  model = OpenStudio::Model::Model.load(OpenStudio::Path.new(input)).get
  window = model.getSubSurfaces.find { |item| item.handle.to_s == args.fetch('object_id') }
  raise 'The target window is missing' unless window && window.surface.is_initialized
  parent = window.surface.get
  raise 'The target facade changed' unless parent.nameString == args.fetch('parent') && parent.outsideBoundaryCondition == 'Outdoors'
  points = OpenStudio::Point3dVector.new
  args.fetch('vertices').each { |x, y, z| points << OpenStudio::Point3d.new(x, y, z) }
  group = OpenStudio::Model::ShadingSurfaceGroup.new(model)
  group.setName("#{window.nameString} overhang group")
  raise 'Cannot attach overhang to its space' unless group.setSpace(parent.space.get)
  shade = OpenStudio::Model::ShadingSurface.new(points, model)
  shade.setName("#{window.nameString} overhang")
  raise 'Cannot assign the shade group' unless shade.setShadingSurfaceGroup(group)
  raise 'Could not save shading candidate' unless model.save(OpenStudio::Path.new(output), true)
  File.write(result, JSON.generate(shade: shade.nameString, space: parent.space.get.nameString))
rescue StandardError => error
  File.write(result, JSON.generate(error: error.message))
end
