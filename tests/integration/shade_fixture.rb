# frozen_string_literal: true
require 'openstudio'
include OpenStudio::Model

def polygon(x0, x1, z0, z1)
  points = OpenStudio::Point3dVector.new
  [[x0,z1], [x0,z0], [x1,z0], [x1,z1]].each { |x,z| points << OpenStudio::Point3d.new(x,0,z) }
  points
end

path = OpenStudio::Path.new(ARGV.fetch(0))
if File.exist?(path.to_s)
  model = Model.load(path).get
else
  model = Model.new
  space = Space.new(model)
  space.setThermalZone(ThermalZone.new(model))
  space.setXOrigin(20)
  space.setYOrigin(-10)
  space.setZOrigin(5)
  space.setDirectionofRelativeNorth(37)
  wall = Surface.new(polygon(0,9,0,3),model)
  wall.setSpace(space)
  wall.setSurfaceType('Wall')
  wall.setOutsideBoundaryCondition('Outdoors')
  wall_construction = Construction.new(model)
  wall_construction.insertLayer(0,StandardOpaqueMaterial.new(model))
  wall.setConstruction(wall_construction)
  glass = Construction.new(model)
  glass.insertLayer(0,SimpleGlazing.new(model))
  [[1,2,'Beta'],[2,3,'Arbitrary'],[5,7,'South 71']].each do |a,b,name|
    win = SubSurface.new(polygon(a,b,1,2.4),model)
    win.setName(name)
    win.setSubSurfaceType('FixedWindow')
    win.setSurface(wall)
    win.setConstruction(glass)
  end
  raise unless model.save(path,true)
end
workspace = OpenStudio::EnergyPlus::ForwardTranslator.new.translateModel(model)
raise unless workspace.save(OpenStudio::Path.new(ARGV.fetch(1)),true)
