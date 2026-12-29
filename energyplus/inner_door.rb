# Override only the calibrated inner-door schedule. Null restores the original profile.
require 'openstudio'
require 'json'

input, output, request, result = ARGV
args = JSON.parse(File.read(request))
model = OpenStudio::Model::Model.load(OpenStudio::Path.new(input)).get
schedule = model.getScheduleRulesetByName(args.fetch('schedule')).get
actuator = OpenStudio::Model::EnergyManagementSystemActuator.new(schedule, 'Schedule:Year', 'Schedule Value')
actuator.setName('InnerDoorOverride')
program = OpenStudio::Model::EnergyManagementSystemProgram.new(model)
program.setName('InnerDoorPolicy')
args.fetch('lines').each { |line| program.addLine(line) }
manager = OpenStudio::Model::EnergyManagementSystemProgramCallingManager.new(model)
manager.setName('InnerDoorManager')
raise 'Invalid calling point' unless manager.setCallingPoint('BeginZoneTimestepBeforeInitHeatBalance')
manager.addProgram(program)
raise 'Cannot save inner-door strategy' unless model.save(OpenStudio::Path.new(output), true)
File.write(result, JSON.generate(schedule: schedule.nameString, policy: args.fetch('value')))
