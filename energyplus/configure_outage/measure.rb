# frozen_string_literal: true
require 'date'
require 'json'

class ConfigureOutage < OpenStudio::Measure::EnergyPlusMeasure
  def name
    'Configure 24 Hour Power Outage'
  end

  def description
    'Add heat resilience outputs and optionally interrupt modeled electrical loads and cooling for 24 hours.'
  end

  def modeler_description
    'Applied after building-specific capacitance measures. Retains the existing weather, occupancy, ventilation and pre-event model states.'
  end

  def arguments(_workspace)
    args = OpenStudio::Measure::OSArgumentVector.new
    %w[config_json].each { |key| args << OpenStudio::Measure::OSArgument.makeStringArgument(key, true) }
    args
  end

  def objects(workspace, type)
    workspace.getObjectsByType(type.to_IddObjectType)
  end

  def add(workspace, *fields)
    input = OpenStudio::IdfObject.load(fields.join(",\n") + ';')
    raise "Invalid IDF object: #{fields.first(2)}" if input.empty?
    result = workspace.addObject(input.get)
    raise "Unable to add #{fields.first(2)}" if result.empty?
    result.get
  end

  def output(workspace, key, variable, schedule = nil)
    fields = ['Output:Variable', key, variable, 'Timestep']
    fields << schedule if schedule
    add(workspace, *fields)
  end

  def configure_annual(workspace, zones, year)
    period = objects(workspace, 'RunPeriod')
    raise 'The annual scenario requires one registered RunPeriod' unless period.length == 1

    # Weather-year day labels control the representative annual calendar.
    fields = { 1 => '1', 2 => '1', 3 => year.to_s, 4 => '12', 5 => '31', 6 => year.to_s, 7 => '',
               9 => 'No', 13 => 'No' }
    fields.each do |index, value|
      raise "Unable to configure the annual RunPeriod field #{index}" unless period.first.setString(index, value)
    end
    %w[Electricity:Facility Electricity:HVAC InteriorLights:Electricity InteriorEquipment:Electricity
       ExteriorLights:Electricity Fans:Electricity Cooling:Electricity].each do |meter|
      add(workspace, 'Output:Meter', meter, 'Hourly')
    end
    %w[Sensible Latent].each do |load|
      add(workspace, 'Output:Variable', '*', "Zone Ideal Loads Supply Air #{load} Cooling Energy", 'Hourly')
    end
    zones.each do |zone|
      output(workspace, zone, 'Zone Mean Air Temperature')
      output(workspace, zone, 'Zone People Occupant Count')
      output(workspace, zone, 'Zone Cooling Setpoint Not Met While Occupied Time')
    end
    sql = objects(workspace, 'Output:SQLite')
    if sql.empty?
      add(workspace, 'Output:SQLite', 'SimpleAndTabular')
    else
      raise 'Unable to enable tabular SQL reports' unless sql.first.setString(0, 'SimpleAndTabular')
    end
    report = objects(workspace, 'Output:Table:SummaryReports').first
    if report.nil?
      add(workspace, 'Output:Table:SummaryReports', 'AnnualBuildingUtilityPerformanceSummary')
    elsif (0...report.numFields).none? { |i| %w[ALLSUMMARY ALLSUMMARYANDMONTHLY ANNUALBUILDINGUTILITYPERFORMANCESUMMARY].include?(report.getString(i).to_s.upcase) }
      group = OpenStudio::StringVector.new
      group << 'AnnualBuildingUtilityPerformanceSummary'
      raise 'Unable to request the annual building utility summary' if report.pushExtensibleGroup(group).empty?
    end
  end

  def outage_schedule(workspace, name, day, start_hour, outage_value, other_value)
    fields = ['Schedule:Compact', name, 'Baseline Binary']
    periods = [[day - 1, ['Until: 24:00', other_value]]]
    if start_hour.zero?
      periods << [day, ['Until: 24:00', outage_value]]
    else
      split = format('Until: %02d:00', start_hour)
      periods << [day, [split, other_value, 'Until: 24:00', outage_value]]
      periods << [day + 1, [split, outage_value, 'Until: 24:00', other_value]]
    end
    periods << [Date.new(day.year, 12, 31), ['Until: 24:00', other_value]]
    periods.each do |last, values|
      fields.concat(["Through: #{last.strftime('%m/%d')}", 'For: AllDays', *values])
    end
    add(workspace, *fields)
  end

  def run(workspace, runner, user_arguments)
    super(workspace, runner, user_arguments)
    return false unless runner.validateUserArguments(arguments(workspace), user_arguments)

    config = JSON.parse(runner.getStringArgumentValue('config_json', user_arguments))
    zones = config.fetch('zones')
    all_zones = objects(workspace, 'Zone').map(&:nameString)
    raise 'Unknown EnergyPlus output zones' unless (zones.map(&:upcase) - all_zones.map(&:upcase)).empty?
    if config['annual']
      configure_annual(workspace, zones, config.fetch('annual_calendar_year'))
      runner.registerFinalCondition('Annual facility, HVAC, cooling-demand and occupied-zone outputs requested.')
      return true
    end
    day = Date.iso8601(config.fetch('outage_date'))
    hour = config.fetch('start_hour', 0)
    raise 'Expected a midnight or noon outage outside year boundaries' unless [0, 12].include?(hour) && day.yday > 1 && (day + 2).year == day.year
    outage = config.fetch('outage')
    actuators = objects(workspace, 'EnergyManagementSystem:Actuator')
    equipment = objects(workspace, 'OtherEquipment')
    intermittent, ems_equipment = equipment.partition { |item| item.nameString.start_with?('ScheduledCoolingExtraction_') }
    expected_ems = ems_equipment.map(&:nameString)
    if config['audit_adapter']
      native = workspace.objects.map { |obj| obj.iddObject.name }.grep(/\A(?:AirLoopHVAC|PlantLoop|ZoneHVAC[:_])(?!.*(?:EquipmentList|EquipmentConnections))/i)
      raise "This outage adapter does not control native HVAC components: #{native.uniq.first(6).join(', ')}" unless native.empty?
      add(workspace, 'Output:Meter', 'Electricity:Facility', 'Timestep')
      add(workspace, 'Output:SQLite', 'Simple') if objects(workspace, 'Output:SQLite').empty?
    end
    sensible = expected_ems.filter_map do |key|
      key[/\A(B518|F0[1-5]B5\d{2}) Dynamic Split AC Sensible Removal\z/, 1]
    end
    unless expected_ems.count { |key| key.start_with?('ACMoistureRemoval_') } + sensible.length == expected_ems.length
      raise 'Unclassified OtherEquipment in source model'
    end

    add(workspace, 'ScheduleTypeLimits', 'Baseline Binary', 0, 1, 'Discrete')
    if outage
      outage_schedule(workspace, 'Baseline Grid Available', day, hour, 0, 1)
      outage_schedule(workspace, 'Baseline Audit Window', day, hour, 1, 0)
    else
      add(workspace, 'Schedule:Constant', 'Baseline Grid Available', 'Baseline Binary', 1)
    end
    # A standalone translated candidate is inert. Bind the controller to the
    # very same grid schedule as the outage loads, including multi-day runs.
    objects(workspace, 'EnergyManagementSystem:Sensor').each do |sensor|
      next unless sensor.nameString == 'DoorGridAvailable'
      raise 'Unexpected door grid sensor' unless sensor.getString(1).to_s == 'Always On Fraction' &&
                                                sensor.getString(2).to_s == 'Schedule Value'
      raise 'Cannot bind door outage signal' unless sensor.setString(1, 'Baseline Grid Available')
    end
    output(workspace, 'Baseline Grid Available', 'Schedule Value')
    output(workspace, 'Environment', 'Site Outdoor Air Barometric Pressure')
    output(workspace, 'Environment', 'Site Outdoor Air Drybulb Temperature')

    comfort_variables = ['Zone Mean Air Temperature', 'Zone Air Relative Humidity', 'Zone Air Humidity Ratio', 'Zone Mean Radiant Temperature']
    zones.each do |zone|
      comfort_variables.each { |variable| output(workspace, zone, variable) }
    end

    audit_variables = ['Zone Other Equipment Convective Heating Rate', 'Zone Other Equipment Latent Gain Rate']
    if outage
      # The auditing schedule avoids storing building-wide diagnostics outside the event.
      audit_variables.each { |variable| output(workspace, '*', variable, 'Baseline Audit Window') }
    end

    targets = %w[Lights ElectricEquipment].flat_map do |type|
      objects(workspace, type).map { |item| [type, item.nameString] }
    end
    targets.concat(intermittent.map { |item| ['OtherEquipment', item.nameString] })

    if outage
      add(workspace, 'EnergyManagementSystem:Sensor', 'BaselinePowerAvailable', 'Baseline Grid Available', 'Schedule Value')
      if config.fetch('close_taoyuan_dorm_windows', false)
        dorms = %w[TZ_F05_B517 TZ_F05_B518 TZ_F05_B519]
        by_zone = objects(workspace, 'ZoneVentilation:DesignFlowRate').select do |obj|
          dorms.include?(obj.getString(1).to_s.upcase)
        end
        unless by_zone.map(&:nameString) == ['B518 Open Window Ventilation']
          raise 'Unexpected dorm window airflow objects'
        end
        schedule = by_zone.first.getString(2).get
        unless objects(workspace, 'Schedule:Year').any? { |obj| obj.nameString == schedule }
          raise 'Missing B518 window schedule'
        end
        add(workspace, 'EnergyManagementSystem:Actuator', 'BaselineWindowSchedule', schedule, 'Schedule:Year', 'Schedule Value')
        add(workspace, 'EnergyManagementSystem:Program', 'BaselineDormWindowControl',
            'IF BaselinePowerAvailable < 0.5', 'SET BaselineWindowSchedule = 0',
            'ELSE', 'SET BaselineWindowSchedule = Null', 'ENDIF')
        add(workspace, 'EnergyManagementSystem:ProgramCallingManager', 'BaselineDormWindows',
            'BeginZoneTimestepBeforeInitHeatBalance', 'BaselineDormWindowControl')
        output(workspace, dorms[1], 'Zone Ventilation Current Density Air Change Rate')
        output(workspace, dorms[1], 'Zone Infiltration Current Density Air Change Rate')
      end
      programs = objects(workspace, 'EnergyManagementSystem:Program')
      wet_coils = programs.select { |item| item.nameString.start_with?('WetCoilMoisture') }
      raise 'Unexpected moisture program count' unless wet_coils.length == expected_ems.count { |name| name.start_with?('ACMoistureRemoval_') }

      wet_coils.each do |program|
        # Dynamic Liyuan cooling uses one demand for sensible and latent removal.
        # Gate it before either actuator reads it. Never install a second actuator.
        code = program.nameString.delete_prefix('WetCoilMoisture')
        if program.getString(1).to_s.start_with?("SET Err#{code} = ")
          equipment_name = "ScheduledCoolingExtraction_#{code.sub(/R/, '_R')}"
          matches = actuators.select do |item|
            item.nameString == "CoolPower#{code}" && item.getString(1).to_s == equipment_name &&
              item.getString(2).to_s.casecmp('OtherEquipment').zero? && item.getString(3).to_s == 'Power Level'
          end
          line = "SET MQs#{code} = MQs#{code} * MoistureRuntime#{code}"
          unless matches.one? && program.getString(4).to_s == line &&
                 program.getString(5).to_s == "SET CoolPower#{code} = 0 - MQs#{code}" &&
                 targets.delete(['OtherEquipment', equipment_name])
            raise "Unexpected shared cooling controller: #{code}"
          end
          raise "Could not gate #{code}" unless program.setString(4, "#{line} * BaselinePowerAvailable")
          next
        end
        line = program.getString(1).get
        raise "Unexpected wet-coil input: #{program.nameString}" unless line.match?(/^SET MQs\w+ = /i)
        raise "Could not gate #{program.nameString}" unless program.setString(1, "#{line} * BaselinePowerAvailable")
      end

      sensible.each do |prefix|
        controller = programs.find { |item| item.nameString == "#{prefix}DynamicController" }
        raise "Missing #{prefix} controller" unless controller
        target = "#{prefix} Dynamic Split AC Sensible Removal"
        matches = actuators.select do |item|
          item.nameString == "#{prefix}CoolingPower" && item.getString(1).to_s == target &&
            item.getString(2).to_s.casecmp('OtherEquipment').zero?
        end
        raise "Missing or ambiguous sensible actuator for #{target}" unless matches.length == 1
        branch = "IF #{prefix}Available < 0.5"
        line_index = (1...controller.numFields).find do |index|
          controller.getString(index).to_s.strip.casecmp(branch).zero?
        end
        raise "Missing #{prefix} control branch" unless line_index
        unless controller.setString(line_index, "IF (#{prefix}Available < 0.5) || (BaselinePowerAvailable < 0.5)")
          raise "Could not gate #{prefix} controller"
        end
      end

      targets.each do |type, key|
        if actuators.any? { |obj| obj.getString(1).to_s.casecmp(key).zero? && obj.getString(2).to_s.casecmp(type).zero? }
          raise "Existing actuator for #{type} / #{key}"
        end
      end
      manager_programs = targets.each_slice(40).with_index.map do |chunk, group|
        names = chunk.each_with_index.map do |(type, key), index|
          actuator = "BaselinePower#{group}_#{index}"
          control = type == 'OtherEquipment' ? 'Power Level' : 'Electricity Rate'
          add(workspace, 'EnergyManagementSystem:Actuator', actuator, key, type, control)
          actuator
        end
        program = "BaselineControlGroup#{group}"
        add(workspace, 'EnergyManagementSystem:Program', program, 'IF BaselinePowerAvailable < 0.5',
            *names.map { |actuator| "SET #{actuator} = 0" },
            'ELSE', *names.map { |actuator| "SET #{actuator} = Null" }, 'ENDIF')
        program
      end
      unless manager_programs.empty?
        add(workspace, 'EnergyManagementSystem:ProgramCallingManager', 'BaselineOutageLoads', 'BeginZoneTimestepBeforeInitHeatBalance', *manager_programs)
      end
    end
    runner.registerFinalCondition("#{outage ? 'Outage' : 'Normal control'} #{day} #{format('%02d:00', hour)}: #{targets.group_by(&:first).transform_values(&:length)}; #{expected_ems.length} existing cooling and moisture actuators accounted for.")
    true
  rescue StandardError => error
    runner.registerError(error.message)
    false
  end
end

ConfigureOutage.new.registerWithApplication
