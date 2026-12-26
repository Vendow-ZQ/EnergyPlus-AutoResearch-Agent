# frozen_string_literal: true
require 'json'
require 'openstudio'

input, output, request, result = ARGV
begin
  args = JSON.parse(File.read(request))
  model = OpenStudio::Model::Model.load(OpenStudio::Path.new(input)).get
  surfaces = model.getSurfaces.to_h { |surface| [surface.handle.to_s, surface] }
  availability = OpenStudio::Model::ScheduleRuleset.new(model)
  availability.setName(args.fetch('schedule'))
  availability.defaultDaySchedule.addValue(OpenStudio::Time.new(1, 0, 0, 0), 1)
  rule = OpenStudio::Model::ScheduleRule.new(availability)
  rule.setName("#{args.fetch('schedule')} outage disconnect")
  month, day = args.fetch('required_scenario').fetch('outage_date').split('-').drop(1).map(&:to_i)
  date = OpenStudio::Date.new(OpenStudio::MonthOfYear.new(month), day)
  rule.setStartDate(date)
  rule.setEndDate(date)
  rule.setApplyAllDays(true)
  rule.daySchedule.addValue(OpenStudio::Time.new(1, 0, 0, 0), 0)

  fraction, efficiency, inverter_efficiency = args.values_at('value', 'module_efficiency', 'inverter_efficiency')
  inverter = OpenStudio::Model::ElectricLoadCenterInverterSimple.new(model)
  inverter.setName(args.fetch('inverter'))
  inverter.setInverterEfficiency(inverter_efficiency)
  inverter.setAvailabilitySchedule(availability)
  distribution = OpenStudio::Model::ElectricLoadCenterDistribution.new(model)
  distribution.setName(args.fetch('distribution'))
  unless distribution.setElectricalBussType('DirectCurrentWithInverter') &&
         distribution.setGeneratorOperationSchemeType('Baseload') &&
         distribution.setInverter(inverter)
    raise 'Unable to wire the grid-tied PV system'
  end
  arrays = args.fetch('members', [args]).map do |target|
    roof = surfaces.fetch(target.fetch('object_id'))
    unless roof.surfaceType == 'RoofCeiling' && roof.outsideBoundaryCondition == 'Outdoors' && roof.nameString == target.fetch('name')
      raise 'Missing approved exterior PV roof'
    end
    generator = OpenStudio::Model::GeneratorPhotovoltaic.simple(model)
    generator.setName(target.fetch('generator'))
    performance = generator.photovoltaicPerformance.to_PhotovoltaicPerformanceSimple.get
    performance.setName(target.fetch('performance'))
    watts = roof.grossArea * fraction * efficiency * 1000
    unless generator.setSurface(roof) && generator.setHeatTransferIntegrationMode('Decoupled') &&
           generator.setAvailabilitySchedule(availability) && performance.setFractionOfSurfaceAreaWithActiveSolarCells(fraction) &&
           performance.setFixedEfficiency(efficiency) && generator.setRatedElectricPowerOutput(watts) &&
           distribution.addGenerator(generator)
      raise 'OpenStudio rejected the approved roof PV parameters'
    end
    { generator: generator.nameString, rated_dc_w: watts, roof_area_m2: roof.grossArea }
  end
  raise 'Could not save the PV candidate' unless model.save(OpenStudio::Path.new(output), true)
  receipt = { rated_dc_w: arrays.sum { |row| row[:rated_dc_w] }, roof_area_m2: arrays.sum { |row| row[:roof_area_m2] } }
  receipt[:arrays] = arrays if args.key?('members')
  File.write(result, JSON.generate(receipt))
rescue StandardError => error
  File.write(result, JSON.generate(error: error.message))
end
