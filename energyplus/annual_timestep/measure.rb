# frozen_string_literal: true

class SetAnnualTimestep < OpenStudio::Measure::EnergyPlusMeasure
  def name
    'Set annual zone timestep'
  end

  def arguments(_workspace)
    args = OpenStudio::Measure::OSArgumentVector.new
    args << OpenStudio::Measure::OSArgument.makeIntegerArgument('timesteps_per_hour', true)
    args
  end

  def run(workspace, runner, args)
    super(workspace, runner, args)
    return false unless runner.validateUserArguments(arguments(workspace), args)

    steps = runner.getIntegerArgumentValue('timesteps_per_hour', args)
    objects = workspace.getObjectsByType('Timestep'.to_IddObjectType)
    if objects.empty?
      input = OpenStudio::IdfObject.load("Timestep,#{steps};").get
      return true unless workspace.addObject(input).empty?
    elsif objects.length == 1 && objects.first.setInt(0, steps)
      return true
    end
    runner.registerError('Unable to set the annual EnergyPlus zone timestep.')
    false
  end
end

SetAnnualTimestep.new.registerWithApplication
