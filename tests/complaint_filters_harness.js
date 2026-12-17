"use strict";
/* Behavioral harness for app/static/js/complaint-filters.js.
   Run with: node tests/complaint_filters_harness.js */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const source = fs.readFileSync(
    path.join(__dirname, "..", "app", "static", "js", "complaint-filters.js"),
    "utf8"
);

let failures = 0;
function check(name, condition) {
    console.log((condition ? "PASS" : "FAIL") + ": " + name);
    if (!condition) failures++;
}

const sandbox = { window: {} };
vm.createContext(sandbox);
vm.runInContext(source, sandbox);

const api = sandbox.window.CivicTrackComplaintFilters;

const complaints = [
    {
        reference: "CT-1",
        title: "Pothole",
        category: "Road Damage",
        status: "Resolved",
        department: "Public Works",
        location: "BTM Layout, Bengaluru",
        description: "Deep hole",
    },
    {
        reference: "CT-2",
        title: "Water leak",
        category: "Water Leakage",
        status: "In Progress",
        department: "Water Supply",
        location: "Gotagi, Karnataka",
        description: "Pipe burst",
    },
    {
        reference: "CT-3",
        title: "Dark street",
        category: "Streetlight",
        status: "Resolved",
        department: "Electrical",
        location: "Jayanagar, Bengaluru",
        description: "No light",
    },
];

function references(list) {
    return list.map(item => item.reference).join(",");
}

check("all filters pass everything",
      references(api.filterComplaints(complaints, {})) === "CT-1,CT-2,CT-3");
check("status filter",
      references(api.filterComplaints(complaints, { status: "Resolved" })) === "CT-1,CT-3");
check("department filter",
      references(api.filterComplaints(complaints, { department: "Water Supply" })) === "CT-2");
check("category filter",
      references(api.filterComplaints(complaints, { category: "Streetlight" })) === "CT-3");
check("search matches title",
      references(api.filterComplaints(complaints, { search: "pothole" })) === "CT-1");
check("search matches location",
      references(api.filterComplaints(complaints, { search: "gotagi" })) === "CT-2");
check("search matches department",
      references(api.filterComplaints(complaints, { search: "electrical" })) === "CT-3");
check("search is case insensitive",
      references(api.filterComplaints(complaints, { search: "BENGALURU" })) === "CT-1,CT-3");
check("combined filters",
      references(api.filterComplaints(complaints, {
          status: "Resolved", search: "jayanagar",
      })) === "CT-3");
check("no match returns empty",
      api.filterComplaints(complaints, { category: "Drainage" }).length === 0);
check("empty input is safe", api.filterComplaints(null, {}).length === 0);
check("invalid complaint is not matched",
      api.filterComplaints([null, complaints[0]], {}).length === 1);
check("'all' is treated as no filter",
      api.filterComplaints(complaints, {
          status: "all", department: "all", category: "all",
      }).length === 3);

console.log(failures === 0 ? "ALL PASS" : failures + " FAILURE(S)");
process.exit(failures === 0 ? 0 : 1);
