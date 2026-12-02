def merge($managed):
  if type == "object" and ($managed | type) == "object" then
    reduce ($managed | keys_unsorted[]) as $key (.;
      if $managed[$key] == null then
        del(.[$key])
      elif .[$key] == null then
        .[$key] = $managed[$key]
      else
        .[$key] = (.[$key] | merge($managed[$key]))
      end)
  elif type == "array" and ($managed | type) == "array" then
    . + ($managed - .)
  else
    $managed
  end;

merge($managed[0])
