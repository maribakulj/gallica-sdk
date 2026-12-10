"""List the issues of a periodical for one year and resolve the issues of one day."""

from gallica import Gallica

with Gallica() as gallica:
    periodical = gallica.periodical("cb344551004")
    years = periodical.years()
    print(f"{len(years)} years, from {years[0]} to {years[-1]}")

    issues = periodical.issues(1840)
    print(f"{len(issues)} issues in 1840")
    first = issues[0]
    print(first.label, first.date, first.ark)

    if first.date is not None:  # None for an issue dated only by its year
        for issue in periodical.issues_on(first.date):
            print("published that day:", issue.ark)
