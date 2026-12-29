# frozen_string_literal: true
require 'openstudio'
require 'json'

input, output, request, result = ARGV
args = JSON.parse(File.read(request))
model = OpenStudio::Model::Model.load(OpenStudio::Path.new(input)).get
flows = model.getZoneMixings.to_h { |flow| [flow.nameString, flow] }
args.fetch('sensors').each do |name, (key, variable)|
  sensor = OpenStudio::Model::EnergyManagementSystemSensor.new(model, variable)
  sensor.setName(name)
  raise "Missing sensor #{name}" unless sensor.setKeyName(key)
end
args.fetch('actuators').each do |name, target|
  flow = flows.fetch(target)
  raise 'Unexpected inner-door schedule' unless flow.schedule.nameString == 'Dorm Inner Door Open AC Off'
  actuator = OpenStudio::Model::EnergyManagementSystemActuator.new(flow, 'ZoneMixing', 'Air Exchange Flow Rate')
  actuator.setName(name)
end
manager = OpenStudio::Model::EnergyManagementSystemProgramCallingManager.new(model)
manager.setName('DoorDispatch')
raise 'Invalid calling point' unless manager.setCallingPoint('BeginZoneTimestepBeforeInitHeatBalance')
args.fetch('programs').each do |name, lines|
  program = OpenStudio::Model::EnergyManagementSystemProgram.new(model)
  program.setName(name)
  lines.each { |line| program.addLine(line) }
  raise "Missing program #{name}" unless manager.addProgram(program)
end
raise 'Cannot save inner-door strategy' unless model.save(OpenStudio::Path.new(output), true)
File.write(result, JSON.generate(policy: args.fetch('strategy').fetch('id'), rooms: args.fetch('programs').length))
