# Read the seed model without translating it or executing workflow measures.
require 'json'
require 'openstudio'

path, output = ARGV
loaded = OpenStudio::Model::Model.load(OpenStudio::Path.new(path))
abort 'The input is not a compatible OpenStudio model.' unless loaded.is_initialized
model = loaded.get

def identity(object)
  { id: object.handle.to_s, type: object.iddObject.name, name: object.nameString }
end

def field_value(value, properties)
  case properties.type.valueName
  when 'IntegerType' then Integer(value, 10, exception: false) || value
  when 'RealType' then Float(value, exception: false) || value
  else value
  end
end

def fields(object)
  idd = object.iddObject
  (0...[object.numFields, idd.numFields].max).filter_map do |index|
    meta = idd.getField(index)
    next unless meta.is_initialized

    field = meta.get
    properties = field.properties
    explicit = object.getString(index, false)
    explicit = explicit.is_initialized && !explicit.get.empty?
    value = object.getString(index, !explicit)
    data = { field: field.name, index: index, source: 'unset', value: nil }
    if value.is_initialized && !value.get.empty?
      data[:value] = field_value(value.get, properties)
      data[:source] = explicit ? 'explicit' : 'default'
    end
    ext = properties.units
    data[:unit] = ext.get if ext.is_initialized
    if idd.isExtensibleField(index)
      data[:group] = (index - idd.numFields) / idd.properties.numExtensible
    end
    if explicit && properties.type.valueName == 'ObjectListType'
      target = object.getTarget(index)
      data[:references] = [identity(target.get)] if target.is_initialized
    end
    data
  end
end

objects = model.objects.map { |object| identity(object).merge(fields: fields(object)) }
File.write(output, JSON.generate({ version: model.version.str, objects: objects }))
