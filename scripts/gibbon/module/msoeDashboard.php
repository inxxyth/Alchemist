<?php
/*
MSOE Dashboard — Gibbon v31 Custom Module Entry Page (G3 SSO embed)
*/

require_once __DIR__ . '/moduleFunctions.php';

if (isActionAccessible($guid, $connection2, '/modules/MSOE Dashboard/msoeDashboard.php') == false) {
    $page->addError(__('You do not have access to this action.'));
} else {
    $page->breadcrumbs->add(__('MSOE Dashboard'));

    $gibbonPersonID = (string) $session->get('gibbonPersonID');
    $gibbonRoleID = (string) $session->get('gibbonRoleIDPrimary');
    $role = msoeMapRole($connection2, $gibbonRoleID);
    $person = msoeGetPersonDetails($connection2, $gibbonPersonID);
    $assertion = $gibbonPersonID === ''
        ? ''
        : msoeSignAssertion($gibbonPersonID, $role, msoeGetSchoolId(), $person);

    $dashboardUrl = msoeDashboardUrl($assertion);
    $dashboardUrlEsc = htmlspecialchars($dashboardUrl, ENT_QUOTES, 'UTF-8');
    $endpoints = msoeGetEndpoints();
    $docsEsc = htmlspecialchars($endpoints['docs'], ENT_QUOTES, 'UTF-8');
    $healthEsc = htmlspecialchars($endpoints['health'], ENT_QUOTES, 'UTF-8');

    $css = @file_get_contents(__DIR__ . '/msoeDashboard.css');
    if ($css !== false) {
        echo '<style>' . $css . '</style>';
    }

    echo '<div class="msoe-dashboard-embed">';
    echo '<iframe class="msoe-dashboard-frame" src="' . $dashboardUrlEsc
        . '" title="' . __('MSOE Institutional Intelligence Dashboard') . '"></iframe>';
    echo '</div>';

    echo '<p class="msoe-dashboard-fallback">';
    echo __('Trouble loading the dashboard?');
    echo ' <a href="' . $dashboardUrlEsc . '" target="_blank" rel="noopener">'
        . __('Open it in a new tab') . '</a>. ';
    echo '<a href="' . $docsEsc . '" target="_blank" rel="noopener">OpenAPI /docs</a> | ';
    echo '<a href="' . $healthEsc . '" target="_blank" rel="noopener">System /health</a>';
    echo '</p>';

    if ($assertion === '') {
        echo '<p class="msoe-dashboard-note">';
        echo __('Gibbon SSO is not configured (MSOE_GIBBON_SHARED_SECRET). The dashboard will ask for a service key.');
        echo '</p>';
    } else {
        echo '<p class="msoe-dashboard-note">';
        echo __('Single sign-on active. Human approval is required for every write.');
        echo '</p>';
    }
}
