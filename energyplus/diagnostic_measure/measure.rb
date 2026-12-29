# frozen_string_literal: true
require 'json'

class RecordRetrofitOutputs < OpenStudio::Measure::EnergyPlusMeasure
  def name
    'Record retrofit outputs'
  end

  def arguments(_workspace)
    args = OpenStudio::Measure::OSArgumentVector.new
    args << OpenStudio::Measure::OSArgument.makeStringArgument('config_json', true)
    args
  end

  def run(workspace, runner, args)
    super(workspace, runner, args)
    return false unless runner.validateUserArguments(arguments(workspace), args)

    outputs = workspace.getObjectsByType('Output:Variable'.to_IddObjectType)
    present = outputs.filter_map do |object|
      next unless object.getString(2).to_s.casecmp('Timestep').zero?
      next if object.numFields > 3 && !object.getString(3).to_s.empty?

      [object.getString(0).to_s.upcase, object.getString(1).to_s.upcase]
    end
    config = JSON.parse(runner.getStringArgumentValue('config_json', args))
    if config.is_a?(Hash)
      raise 'Unexpected shade method' unless config.fetch('shadow') == 'PixelCounting512'
      settings = workspace.getObjectsByType('ShadowCalculation'.to_IddObjectType)
      raise 'Multiple shadow settings' if settings.size > 1
      if settings.empty?
        shadow = OpenStudio::IdfObject.load('ShadowCalculation,PixelCounting,Periodic,20,15000,SutherlandHodgman,512;').get
        raise 'Cannot register shadow solver' if workspace.addObject(shadow).empty?
      else
        %w[PixelCounting Periodic 20 15000 SutherlandHodgman 512].each_with_index do |value, i|
          raise 'Cannot configure shadow solver' unless settings.first.setString(i, value)
        end
      end
      config = config.fetch('outputs')
    end
    config.each do |key, variable|
      next if present.include?([key.upcase, variable.upcase]) || present.include?(['*', variable.upcase])

      input = OpenStudio::IdfObject.load("Output:Variable,#{key},#{variable},Timestep;").get
      raise "Cannot register #{variable} for #{key}" if workspace.addObject(input).empty?
    end
    true
  rescue StandardError => error
    runner.registerError(error.message)
    false
  end
end

RecordRetrofitOutputs.new.registerWithApplication
