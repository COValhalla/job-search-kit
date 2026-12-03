# Timeline

One YAML file per role, named `<employer>_<role>_<start year>.yaml`. Each file holds every
bullet confirmed for that role, including the detailed ones a one-page resume would leave out.

Template:

```yaml
role: <Title>
company: <Employer>
start_date: <YYYY-MM>
end_date: <YYYY-MM or "present">
location: <City, State>
confirmed: false   # set to true only after the person confirms every fact in this file

context: |
  <Two or three sentences about the organization and team, from the person's own account>

highlights:
  - bullet: "<One achievement, in the person's own facts>"
    keywords: [tag1, tag2]
    emphasis: 3          # 1 to 5; 5 = include first when space is short
    metrics: ""          # only a number the person confirmed
```

Only facts the person's resume or the person confirms go in a file. Leave a field empty and ask
when it is unknown.
