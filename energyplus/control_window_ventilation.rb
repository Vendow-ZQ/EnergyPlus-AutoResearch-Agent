# frozen_string_literal: true
require 'json'
require 'openstudio'

input, output, request, result = ARGV
begin
  args = JSON.parse(File.read(request))
  model = OpenStudio::Model::Model.load(OpenStudio::Path.new(input)).get
  ventilation = model.getZoneVentilationDesignFlowRates.find { |item| item.handle.to_s == args.fetch('object_id') }
  unless ventilation && ventilation.thermalZone.is_initialized && ventilation.thermalZone.get.nameString == args.fetch('zone')
    raise 'The B518 natural ventilation object is missing or linked to a different zone'
  end
  raise 'The existing window control schedule differs' unless ventilation.schedule.nameString == args.fetch('schedule')
  raise 'OpenStudio rejected the minimum indoor/outdoor temperature difference' unless ventilation.setDeltaTemperature(args.fetch('value'))
  raise 'Could not save the ventilation candidate' unless model.save(OpenStudio::Path.new(output), true)
  File.write(result, JSON.generate(ventilation: ventilation.nameString))
rescue StandardError => error
  File.write(result, JSON.generate(error: error.message))
end
