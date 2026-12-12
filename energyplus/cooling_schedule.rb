# frozen_string_literal: true
require 'json'
require 'openstudio'

input, output, request, result = ARGV
begin
  args = JSON.parse(File.read(request))
  model = OpenStudio::Model::Model.load(OpenStudio::Path.new(input)).get
  month, day = args.fetch('date').split('-').drop(1).map(&:to_i)
  date = OpenStudio::Date.new(OpenStudio::MonthOfYear.new(month), day)
  args.fetch('intervals').each do |name, endpoints|
    schedule = model.getScheduleRulesetByName(name).get
    rule = OpenStudio::Model::ScheduleRule.new(schedule)
    rule.setName("#{name} #{args.fetch('phase')} override")
    rule.setStartDate(date)
    rule.setEndDate(date)
    rule.setApplyAllDays(true)
    raise 'Cannot place dated cooling schedule ahead of the baseline rules' unless schedule.setScheduleRuleIndex(rule, 0)
    target = rule.daySchedule
    target.setName("#{name} #{args.fetch('phase')} day")
    endpoints.each do |ending, setting|
      time = OpenStudio::Time.new(0, ending / 60, ending % 60, 0)
      raise 'Cannot set target schedule interval' unless target.addValue(time, setting)
    end
  end
  raise 'Could not save the timed cooling candidate' unless model.save(OpenStudio::Path.new(output), true)
  File.write(result, JSON.generate(schedules: args.fetch('schedules').keys))
rescue StandardError => error
  File.write(result, JSON.generate(error: error.message))
end
