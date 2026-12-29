# Assign a new simple-glazing construction to one window in a candidate OSM.
require 'json'
require 'openstudio'

def glazing_values(glazing)
  visible = glazing.visibleTransmittance
  {
    u_factor: glazing.uFactor,
    shgc: glazing.solarHeatGainCoefficient,
    visible_transmittance: visible.is_initialized ? visible.get : nil
  }
end

def update_window(model, args, cache)
  windows = model.getSubSurfaces.select { |item| item.nameString.casecmp?(args.fetch('window_name')) }
  raise 'The window name must identify exactly one subsurface.' unless windows.length == 1

  window = windows.first
  unless %w[FixedWindow OperableWindow].include?(window.subSurfaceType)
    raise 'The selected subsurface must be a fixed or operable window.'
  end

  assigned = window.construction
  raise 'The window has no resolved construction.' unless assigned.is_initialized

  original = assigned.get.to_Construction
  overlap = original.is_initialized && original.get.nameString == 'Overlapping Sashes Proxy' &&
            window.nameString.match?(/\AOverlap(Left|Right)_F0[1-5]_B5\d\d\z/) && original.get.layers.size == 3
  unless overlap || (original.is_initialized && original.get.layers.size == 1)
    raise 'The window must use a single-layer simple glazing construction.'
  end

  existing = original.get.layers[0].to_SimpleGlazing
  raise 'The window material must be SimpleGlazing.' unless overlap || existing.is_initialized

  before = overlap ? {assembly: original.get.nameString} : glazing_values(existing.get)
  requested = { u_factor: args.fetch('u_factor'), shgc: args.fetch('shgc'),
                visible_transmittance: args.fetch('visible_transmittance', before[:visible_transmittance]) }
  receipt = { window: window.nameString, object_id: window.handle.to_s, before: before,
              construction: original.get.nameString, glazing: overlap ? nil : existing.get.nameString }
  return receipt.merge(status: 'unchanged', after: before) if before == requested

  key = [original.get.handle.to_s, requested]
  construction, glazing = cache[key]
  unless construction
    glazing = OpenStudio::Model::SimpleGlazing.new(model)
    glazing.setName("#{window.nameString} candidate glazing")
    unless glazing.setUFactor(requested[:u_factor]) && glazing.setSolarHeatGainCoefficient(requested[:shgc]) &&
           (requested[:visible_transmittance].nil? || glazing.setVisibleTransmittance(requested[:visible_transmittance]))
      raise 'OpenStudio rejected the requested glazing properties.'
    end
    construction = OpenStudio::Model::Construction.new(model)
    construction.setName("#{window.nameString} candidate window construction")
    raise 'OpenStudio could not construct the replacement glazing.' unless construction.insertLayer(0, glazing)
    cache[key] = [construction, glazing]
  end
  raise 'OpenStudio could not assign the new glazing to the selected window.' unless window.setConstruction(construction)

  receipt.merge(status: 'edited', construction: construction.nameString, glazing: glazing.nameString,
                after: glazing_values(glazing))
end

input, output, request, result = ARGV
begin
  loaded = OpenStudio::Model::Model.load(OpenStudio::Path.new(input))
  raise 'Unable to load the candidate OSM.' unless loaded.is_initialized

  model = loaded.get
  args = JSON.parse(File.read(request))
  cache = {}
  if args.key?('windows')
    approved = args.fetch('windows')
    if args.fetch('whole_building', false)
      exterior = model.getSubSurfaces.select do |item|
        %w[FixedWindow OperableWindow Skylight TubularDaylightDome TubularDaylightDiffuser].include?(item.subSurfaceType) &&
          item.surface.is_initialized && item.surface.get.outsideBoundaryCondition == 'Outdoors'
      end
      if args['inner_balcony']
        openings, exterior = exterior.partition { |w| w.nameString.start_with?('Aperture_') }
        raise 'Expected 130 untouched apertures' unless openings.size == 130
      end
      unless exterior.map { |item| item.handle.to_s }.sort == approved.map { |item| item.fetch('object_id') }.sort
        raise 'The glazing request must cover the entire exterior window inventory.'
      end
    end
    windows = approved.map { |window| update_window(model, window, cache) }
    editing = {windows: windows, status: windows.any? { |row| row[:status] == 'edited' } ? 'edited' : 'unchanged'}
  else
    editing = update_window(model, args, cache)
  end
  if editing[:status] == 'edited' && !model.save(OpenStudio::Path.new(output), true)
    raise 'Unable to save the candidate OSM.'
  end
  File.write(result, JSON.generate(editing))
rescue StandardError => error
  File.write(result, JSON.generate(error: error.message))
end
