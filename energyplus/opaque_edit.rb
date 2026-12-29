# frozen_string_literal: true
require 'json'
require 'openstudio'

def edit_surface(model, args, cache)
  surface = model.getSurfaces.find { |item| item.handle.to_s == args.fetch('surface_id') }
  unless surface && surface.surfaceType == args.fetch('surface_type') && surface.outsideBoundaryCondition == 'Outdoors'
    raise 'Expected an approved exterior surface'
  end
  raise 'The exterior surface must have an explicit construction' if surface.isConstructionDefaulted
  original = surface.construction.get.to_Construction.get
  raise 'The exterior construction changed' unless original.nameString == args.fetch('construction')

  position = args.fetch('layer_index')
  operation = args.fetch('operation')
  material = if operation == 'insert'
               model.getStandardOpaqueMaterials.find { |item| item.nameString == args.fetch('material') }
             else
               original.layers[position].to_StandardOpaqueMaterial.get
             end
  raise 'The approved material changed' unless material && material.nameString == args.fetch('material')

  key = [original.handle.to_s, material.handle.to_s, position, operation, args.fetch('value')]
  assembly, isolated = cache[key]
  unless assembly
    isolated = material.clone(model).to_StandardOpaqueMaterial.get
    isolated.setName("#{surface.nameString} isolated #{args.fetch('material_label')}")
    valid = if %w[board insert_board].include?(operation)
              board = args.fetch('value')
              isolated.setThickness(board.fetch('thickness')) &&
                isolated.setConductivity(board.fetch('conductivity')) &&
                isolated.setDensity(board.fetch('density')) &&
                isolated.setSpecificHeat(board.fetch('specificheat'))
            elsif operation == 'solar_absorptance'
              isolated.setSolarAbsorptance(args.fetch('value'))
            else
              isolated.setThickness(args.fetch('value'))
            end
    raise 'OpenStudio rejected the material property' unless valid

    assembly = original.clone(model).to_Construction.get
    assembly.setName("#{surface.nameString} isolated #{args.fetch('construction_label')}")
    valid = %w[insert insert_board].include?(operation) ? assembly.insertLayer(position, isolated) : assembly.setLayer(position, isolated)
    raise 'Unable to isolate the requested layer' unless valid
    cache[key] = [assembly, isolated]
  end
  raise 'Unable to bind the isolated construction' unless surface.setConstruction(assembly)

  {construction: assembly.nameString, material: isolated.nameString, target: surface.nameString}
end

input, output, request, result = ARGV
begin
  args = JSON.parse(File.read(request))
  model = OpenStudio::Model::Model.load(OpenStudio::Path.new(input)).get
  cache = {}
  receipt = if args.key?('surfaces')
              {surfaces: args.fetch('surfaces').map { |surface| edit_surface(model, surface, cache) }}
            else
              edit_surface(model, args, cache).reject { |key, _| key == :target }
            end
  raise 'Could not save edited surface' unless model.save(OpenStudio::Path.new(output), true)
  File.write(result, JSON.generate(receipt))
rescue StandardError => error
  File.write(result, JSON.generate(error: error.message))
end
