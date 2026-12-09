// Scans text that ships in this repository for email addresses outside example.com and example.test,
// and for home paths. check-kit.mjs and kit.test.mjs use it.

const email = /[\p{L}\p{N}._%+!#$&'*=?^\x60{|}~-]+@([\p{L}\p{N}-]+(?:\.[\p{L}\p{N}-]+)+)/gu;
const allowedDomains = new Set(['example.com', 'example.test']);
const guestPlaceholder = ['}', 'guest.invalid'].join('@');

// The addresses in text whose domain is not exactly example.com or example.test. One exception:
// the desk computes guest placeholders as guest-{random} at guest.invalid, in the reserved .invalid
// domain: an address there whose name ends in a {placeholder} is computed, not one anyone can write to.
export function disallowedEmails(text) {
  return [...text.matchAll(email)]
    .filter(([address, domain]) => !allowedDomains.has(domain.toLowerCase()) && !address.endsWith(guestPlaceholder))
    .map(([address]) => address);
}

const homePath = /\/Users\/|\/Volumes\/|\/home\/[a-z]/;
export const namesHomePath = (text) => homePath.test(text);

// One line per problem, naming the file.
export function scanShipped(file, text) {
  const problems = [];
  if (disallowedEmails(text).length) problems.push(`${file} contains an email outside example.com and example.test`);
  if (namesHomePath(text)) problems.push(`${file} contains a home path`);
  return problems;
}
