# frozen_string_literal: true
require 'json'
require 'openstudio'

input, output, request, result = ARGV
begin
  args = JSON.parse(File.read(request))
  model = OpenStudio::Model::Model.load(OpenStudio::Path.new(input)).get
  roof = model.getSurfaces.find { |surface| surface.handle.to_s == args.fetch('object_id') }
  unless roof && roof.surfaceType == 'RoofCeiling' && roof.outsideBoundaryCondition == 'Outdoors'
    raise 'The approved solar roof does not exist'
  end
  availability = OpenStudio::Model::ScheduleRuleset.new(model)
  availability.setName(args.fetch('schedule'))
  availability.defaultDaySchedule.addValue(OpenStudio::Time.new(1, 0, 0, 0), 1)
  rule = OpenStudio::Model::ScheduleRule.new(availability)
  rule.setName('B518 PV grid outage disconnect')
  month, day = args.fetch('required_scenario').fetch('outage_date').split('-').drop(1).map(&:to_i)
  date = OpenStudio::Date.new(OpenStudio::MonthOfYear.new(month), day)
  rule.setStartDate(date)
  rule.setEndDate(date)
  rule.setApplyAllDays(true)
  rule.daySchedule.addValue(OpenStudio::Time.new(1, 0, 0, 0), 0)

  generator = OpenStudio::Model::GeneratorPhotovoltaic.simple(model)
  generator.setName(args.fetch('generator'))
  performance = generator.photovoltaicPerformance.to_PhotovoltaicPerformanceSimple.get
  performance.setName(args.fetch('performance'))
  fraction, efficiency, inverter_efficiency = args.values_at('value', 'module_efficiency', 'inverter_efficiency')
  unless generator.setSurface(roof) && generator.setHeatTransferIntegrationMode('Decoupled') &&
         generator.setAvailabilitySchedule(availability) && performance.setFractionOfSurfaceAreaWithActiveSolarCells(fraction) &&
         performance.setFixedEfficiency(efficiency) && generator.setRatedElectricPowerOutput(roof.grossArea * fraction * efficiency * 1000)
    raise 'OpenStudio rejected the approved roof PV parameters'
  end

  inverter = OpenStudio::Model::ElectricLoadCenterInverterSimple.new(model)
  inverter.setName(args.fetch('inverter'))
  inverter.setInverterEfficiency(inverter_efficiency)
  inverter.setAvailabilitySchedule(availability)
  distribution = OpenStudio::Model::ElectricLoadCenterDistribution.new(model)
  distribution.setName(args.fetch('distribution'))
  unless distribution.setElectricalBussType('DirectCurrentWithInverter') &&
         distribution.setGeneratorOperationSchemeType('Baseload') &&
         distribution.setInverter(inverter) && distribution.addGenerator(generator)
    raise 'Unable to wire the grid-tied PV system'
  end
  raise 'Could not save the PV candidate' unless model.save(OpenStudio::Path.new(output), true)
  File.write(result, JSON.generate(rated_dc_w: roof.grossArea * fraction * efficiency * 1000, roof_area_m2: roof.grossArea))
rescue StandardError => error
  File.write(result, JSON.generate(error: error.message))
end
