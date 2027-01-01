===================
Customization Guard
===================

Customization Guard records every change made to the customizable parts of Odoo: views, fields, menus,
automations, access rules, system parameters and more. Each change keeps the person, the time, the values
before and after plus a readable difference. Customizing can be locked so that only Editors may change these
objects, after entering their own password again. Risky changes wait for review, alerts go to the people you
choose and any change can be undone.

.. contents:: Contents
   :local:
   :depth: 2

Requirements
============

* Odoo 20, Community or Enterprise.
* Odoo.sh or On Premise. The app contains Python code, so it cannot be installed on Odoo Online.
* The apps General Settings, Discuss and Automation Rules. They are part of Community and install on their own.
* Odoo Studio is not needed. When Studio is installed (Enterprise), changes saved in Studio are recorded and locked like any other.

Installation
============

Odoo.sh
-------

#. Add the folder ``prisma_customization_guard`` to your project repository and push it.
#. In Odoo, open Apps, click Update Apps List, search for Customization Guard and click Activate.

On Premise
----------

#. Copy the folder ``prisma_customization_guard`` into a folder of your addons path.
#. Restart Odoo.
#. Open Apps, click Update Apps List, search for Customization Guard and click Activate.

After installation, fifteen objects are watched and changes are recorded at once. Locking stays off until you
switch it on.

Upgrading
=========

Replace the folder with the new version, restart Odoo and click Upgrade on the app in Apps. Your settings,
watched objects and log are kept.

Access rights
=============

The app adds three access levels in Settings, Users:

.. list-table::
   :header-rows: 1
   :widths: 20 80

   * - Level
     - What it allows
   * - Auditor
     - Reads the change log and the events, reviews changes, uses the analysis and prints the change report.
   * - Manager
     - Everything an Auditor does, plus Settings, Watched Objects and Undo This Change.
   * - Editor
     - May change locked objects when locking is on. The usual Odoo rights still apply: an Editor also needs
       Administration rights to customize.

The administrator is Manager and Editor after installation. Nobody can edit or delete lines of the log from
the screens.

Getting started
===============

#. Open Customization Guard, Configuration, Settings.
#. Click Editors and add the people who may customize.
#. Switch on Lock Customizing and choose the Unlock Step.
#. Under Review and Alerts, choose who receives alerts.
#. Save.

From now on, a person who is not an Editor is refused when saving a change to a locked object. An Editor who
saves while locked sees a message with an Unlock button.

Daily use
=========

Overview
--------

One card per watched object with its risk level, whether it is locked, the number of changes in the last 30
days, the changes waiting for review and the date of the last change. Click a card to open its changes.

Change Log
----------

Changes, Change Log lists every change, newest first. Each line has a plain sentence such as
*Changed view sale.order.form.delivery.window on Sales Order (fields added: client_order_ref)*.

Use the filters To Review, High Risk, My Changes, Studio, Developer Mode, API, Settings Screen, Created,
Changed, Deleted, Undone and the date filters. Group by person, object, Applies To, risk, source, kind,
review or day. Export the list to Excel with the standard export.

Open a line to see:

* **Change**: date, person, kind, object, record, the business object it applies to and the risk.
* **Where**: source, whether it was made while unlocked, IP address, browser and country.
* **Values**: each changed field with its value before and after.
* **Difference**: for views, Python code, email templates and system parameters, a line by line difference.
  Added lines are green, removed lines are red.
* **Before and After**: the full text before and after.
* **Review**: reviewer, date and note.

Open Record opens the customized record itself.

Sources
-------

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Source
     - Meaning
   * - Studio
     - Saved from Odoo Studio.
   * - Developer Mode
     - Saved from a screen while developer mode was on, for example Settings, Technical.
   * - Screens
     - Saved from a screen without developer mode.
   * - API
     - Saved through XML-RPC, JSON-RPC or JSON-2.
   * - Import
     - Saved by importing a file.
   * - Settings Screen
     - Changed by Odoo while Settings were saved. Never locked, reviewed or alerted.
   * - Scheduled or System
     - Saved by a scheduled action or a server script.

Unlocking
---------

When locking is on, an Editor unlocks in one of two ways:

* Save the change. The message *Customizing is locked* shows an Unlock button.
* Open Customization Guard, Unlock.

Enter your own Odoo password plus your 2FA code when Settings ask for it, then click Unlock. Customizing stays
unlocked for the minutes set in Settings, in that browser only. Save your change again. Lock Now locks again
before the time is over.

After the number of wrong attempts set in Settings, unlocking is paused for a few minutes. Every unlock, wrong
attempt, pause and refused change is listed in Changes, Unlocks and Blocked Changes.

In Studio
---------

With Studio (Enterprise), the module Customization Guard for Studio installs by itself. When an Editor clicks the
Studio icon while customizing is locked, *Unlock to Open Studio* appears before Studio opens: enter your
password, the 2FA code when asked and the reason, then click Unlock. Nothing interrupts the work in Studio after
that and each save keeps the unlock alive. Someone who is not an Editor or who clicks outside the change hours
is told why and Studio stays closed.

The Guard button in the Studio toolbar shows the time left, the reason and your Studio changes. Open Change Log
opens the log in a new tab; Lock Now and Close Studio locks again. Settings: Ask When Opening Studio, Stay Unlocked
While Working in Studio, Lock When Leaving Studio and Reason for Unlocking.

Review
------

Changes from the risk level set in Settings appear in Changes, To Review. An Auditor opens a change, writes a
note on the Review tab and clicks Approve or Reject. Review Again puts it back in the list. In the list, select
several changes and use Actions, Approve to approve them together.

Undo a change
-------------

A Manager opens a changed record line and clicks Undo This Change. The window shows the values that come back.
When the same record was changed again later, a warning says how many later changes are replaced as well.
Click Undo. The undo is recorded as a change of its own and the original line shows the ribbon Undone.

When locking is on, the Manager must be an Editor and unlocked to undo. Created and deleted records cannot be
undone; delete or create them again by hand.

Reports
=======

* **Reporting, Changes Analysis**: graph and pivot of changes by day, risk, object, person or source.
* **Reporting, Events Analysis**: graph and pivot of unlocks, wrong attempts and refused changes.
* **Reporting, Print Change Report**: choose the period, people, objects, lowest risk, kind and source. Print PDF
  gives totals per risk, person and object, every change with its values and differences plus the unlocks and
  refused changes. Open as List shows the same changes on screen.

Configuration
=============

Settings
--------

Open Customization Guard, Configuration, Settings. The same page is in Settings, Customization Guard.

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Setting
     - Effect
   * - Lock Customizing
     - Only Editors change locked objects.
   * - Unlock Step
     - No unlock step; own password; own password and 2FA code when the user has 2FA; own password and 2FA
       code with 2FA required.
   * - Unlocked For
     - Minutes customizing stays unlocked in the browser.
   * - Wrong Attempts Allowed, Pause After Wrong Attempts
     - How many wrong passwords or codes pause unlocking and for how long.
   * - Change Hours
     - Days of the week and hours when customizing is allowed, in the Editor's time zone.
   * - Allow API Changes
     - Editors may change locked objects through the API without unlocking, for deployment scripts.
   * - Allow Scheduled Actions
     - Scheduled actions and server scripts running as an Editor may change locked objects.
   * - Record IP Address, Browser, Country
     - Details stored with each change and event.
   * - Leave Website Pages Out
     - Pages changed in the website editor are not recorded.
   * - Record Scheduled Changes
     - Record changes made by scheduled actions and scripts.
   * - Record Changes Made By Saving Settings
     - Record the views and groups Odoo switches when Settings are saved.
   * - Record Automatic Changes
     - Also record changes Odoo makes on its own behalf while someone works.
   * - Keep Log For, Always Keep High Risk Changes
     - Days to keep the log. 0 keeps it for ever. Changes waiting for review are always kept.
   * - Changes To Review
     - No review; high risk; medium and high risk; every change.
   * - Alerts, Alert On Blocked Changes, Alert Recipients
     - Email right after a change from the chosen risk level and after refused changes.
   * - Summary Email
     - No summary, daily or weekly list of changes and refused attempts to the alert recipients.

Watched Objects
---------------

Configuration, Watched Objects lists the objects with these columns:

* **Watched**: switch the object off to stop recording and locking it.
* **Record Changes**: keep a line in the log for every change.
* **Lock**: include the object in locking.
* **Risk**: low, medium or high. Used for reviews, alerts and reports.
* **Alert**: send an alert on every change of this object, whatever its risk.
* **Only These Fields** and **Never Record** on the form: limit the fields that are recorded.

Reference: watched objects
==========================

.. list-table::
   :header-rows: 1
   :widths: 25 12 10 53

   * - Object
     - Risk
     - Lock
     - What it covers
   * - Views
     - Medium
     - Yes
     - Forms, lists, kanban, search and report layouts.
   * - Fields
     - Medium
     - Yes
     - New fields, labels, required and read only settings, deleted fields.
   * - Selection Values
     - Low
     - Yes
     - Options of drop down fields.
   * - Models
     - High
     - Yes
     - New objects made in Studio or developer mode.
   * - Menus
     - Low
     - Yes
     - Menu items, their order and who sees them.
   * - Window Actions
     - Low
     - Yes
     - What a menu opens.
   * - Server Actions
     - High
     - Yes
     - Actions that update records, send messages or run Python code.
   * - Automation Rules
     - High
     - Yes
     - Rules that run when records change or dates pass.
   * - Scheduled Actions
     - High
     - Yes
     - Active, interval, user and priority of scheduled jobs.
   * - Reports
     - Medium
     - Yes
     - Printed documents and their paper format.
   * - Access Rules
     - High
     - Yes
     - Who may read, create, change or delete records and which records.
   * - Groups
     - High
     - No
     - Groups, the groups they include, menus and views.
   * - User Access Rights
     - High
     - No
     - Groups given to users, users switched on or off.
   * - System Parameters
     - High
     - Yes
     - Technical settings such as the web address.
   * - Email Templates
     - Low
     - No
     - Texts of the emails Odoo sends.
   * - Default Values
     - Low
     - No
     - Company wide defaults. Not watched until you switch it on.

What is never recorded or blocked
=================================

* Installing, upgrading and uninstalling apps.
* Changes Odoo makes on its own behalf with administrator rights, unless Record Automatic Changes is on.
* Website pages, unless Leave Website Pages Out is off.
* Default values people set for themselves.
* Automatic copies of a custom field that Odoo adds on objects that inherit it.

Privacy
=======

The app makes no outside connection. The country comes from Odoo's own local GeoIP file when the server has
one. Passwords and 2FA codes are checked by Odoo and never stored. Alerts are sent through your own mail server.

Troubleshooting
===============

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - Message or symptom
     - Cause and fix
   * - Customizing is locked. Only Customization Editors may change ...
     - The person is not an Editor. Add them to the Editors or switch Lock off for that object.
   * - Customizing is locked. Unlock it with your password ...
     - Click Unlock, enter your password, then save again.
   * - Customizing is only allowed during the change hours ...
     - Change Hours is on and it is outside the days or hours set. Change them in Settings.
   * - Changing ... records through the API is not allowed
     - Switch on Allow API Changes and let the script sign in as an Editor.
   * - Too many wrong attempts
     - Wait for the pause set in Settings, then try again.
   * - Two factor authentication is required to unlock
     - Switch on 2FA in My Preferences, Security. Or choose another Unlock Step.
   * - No alerts arrive
     - Check Alert Recipients and that the outgoing mail server works.
   * - The undo button is missing
     - Only changed records can be undone, by a Manager, once. A line already undone shows the ribbon Undone.

Support
=======

Prisma Consulting, ceo@prismaconsults.com, https://www.prismaconsults.com
