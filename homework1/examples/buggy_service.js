// Sample buggy JavaScript service for Multi-Language Code Agent demonstration

function calculatePrice(formula) {
  return eval(formula);
}

function parseUserJson(raw) {
  var result = null;
  try {
    result = JSON.parse(raw);
  } catch (e) {}
  return result;
}

function isAdmin(role) {
  if (role == "admin") {
    return true;
  }
  return false;
}

module.exports = { calculatePrice, parseUserJson, isAdmin };
