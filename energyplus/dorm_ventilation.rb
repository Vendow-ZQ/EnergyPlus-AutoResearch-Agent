# frozen_string_literal: true
require 'json'
require 'openstudio'

def override(schedule, date, value)
  rule = OpenStudio::Model::ScheduleRule.new(schedule)
  rule.setStartDate(date)
  rule.setEndDate(date)
  rule.setApplyAllDays(true)
  raise 'Override priority' unless schedule.setScheduleRuleIndex(rule, 0)
  raise 'Override day' unless rule.daySchedule.addValue(OpenStudio::Time.new(1, 0, 0, 0), value)
end

input, output, request, result = ARGV
begin
  args = JSON.parse(File.read(request))
  model = OpenStudio::Model::Model.load(OpenStudio::Path.new(input)).get
  original = model.getZoneVentilationDesignFlowRates.fetch(0)
  raise 'Unexpected original airflow' unless model.getZoneVentilationDesignFlowRates.size == 1 &&
    original.thermalZone.get.nameString == 'TZ_F05_B518' && original.schedule.nameString == args.fetch('old')
  month, day = args.fetch('day').split('-').drop(1).map(&:to_i)
  date = OpenStudio::Date.new(OpenStudio::MonthOfYear.new(month), day)
  other = original.schedule.clone(model).to_ScheduleRuleset.get
  other.setName(args.fetch('other'))
  override(other, date, 0)
  raise 'Cannot isolate original ventilation' unless original.setSchedule(other)
  event = OpenStudio::Model::ScheduleRuleset.new(model)
  event.setName(args.fetch('event'))
  event.defaultDaySchedule.addValue(OpenStudio::Time.new(1, 0, 0, 0), 0)
  override(event, date, 1)
  bindings = {}
  args.fetch('members').each do |row|
    zone = model.getThermalZoneByName(row.fetch('zone')).get
    win = model.getSubSurfaceByName(row.fetch('name')).get
    raise 'Window zone mismatch' unless win.surface.get.space.get.thermalZone.get == zone && win.subSurfaceType == 'OperableWindow'
    vent = OpenStudio::Model::ZoneVentilationDesignFlowRate.new(model)
    vent.setName(row.fetch('vent'))
    unless vent.setSchedule(event) && vent.setVentilationType('Natural') &&
           vent.setAirChangesperHour(row.fetch('ach')) && vent.setDeltaTemperature(args.fetch('value')) &&
           vent.addToThermalZone(zone)
      raise 'Cannot configure dorm ventilation'
    end
    bindings[vent.nameString] = vent.thermalZone.get.nameString
  end
  raise 'Cannot save ventilation model' unless model.save(OpenStudio::Path.new(output), true)
  File.write(result, JSON.generate(bindings: bindings))
rescue StandardError => error
  File.write(result, JSON.generate(error: error.message))
end
