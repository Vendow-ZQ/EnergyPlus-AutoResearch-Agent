# frozen_string_literal: true

require_relative '../configure_outage/measure'

class ConfigureOutageDuration < ConfigureOutage
  def name
    'Configure Multi-day Power Outage'
  end

  def run(workspace, runner, user_arguments)
    config = JSON.parse(runner.getStringArgumentValue('config_json', user_arguments))
    hours = config.fetch('outage_hours')
    raise 'Unsupported multi-day outage length' unless [48, 72, 168].include?(hours)

    @outage_days = hours / 24
    super
  end

  def outage_schedule(workspace, name, day, start_hour, outage_value, other_value)
    restore_day = day + @outage_days
    fields = ['Schedule:Compact', name, 'Baseline Binary']
    periods = [[day - 1, ['Until: 24:00', other_value]]]
    if start_hour.zero?
      periods << [restore_day - 1, ['Until: 24:00', outage_value]]
    else
      split = format('Until: %02d:00', start_hour)
      periods << [day, [split, other_value, 'Until: 24:00', outage_value]]
      periods << [restore_day - 1, ['Until: 24:00', outage_value]]
      periods << [restore_day, [split, outage_value, 'Until: 24:00', other_value]]
    end
    periods << [Date.new(day.year, 12, 31), ['Until: 24:00', other_value]]
    periods.each do |last, values|
      fields.concat(["Through: #{last.strftime('%m/%d')}", 'For: AllDays', *values])
    end
    add(workspace, *fields)
  end
end

ConfigureOutageDuration.new.registerWithApplication
