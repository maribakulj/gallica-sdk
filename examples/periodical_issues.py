"""List the issues of a periodical for one year and resolve the issues of one day."""

from gallica import Gallica

with Gallica() as gallica:
    periodical = gallica.periodical("cb344551004")
    years = periodical.years()
    print(f"{len(years)} years, from {years[0]} to {years[-1]}")

    issues = periodical.issues(1840)
    print(f"{len(issues)} issues in 1840")
    first_day, first_issue = issues[0]
    print(first_day, first_issue.ark)

    for document in periodical.issues_on(first_day):
        print("published that day:", document.ark)
