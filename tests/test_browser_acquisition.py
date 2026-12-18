"""Opt-in Chrome workflow with a simulated camera. No physical camera is used."""
import tempfile
from pathlib import Path
from shutil import which

import pytest
from selenium import webdriver
from selenium.webdriver import ActionChains
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as conditions
from selenium.webdriver.support.ui import WebDriverWait

from tests.conftest import PASSWORD
from tests.image_helpers import encode, pattern

pytestmark = [pytest.mark.browser, pytest.mark.django_db(transaction=True)]


@pytest.fixture
def chrome(settings):
    with tempfile.TemporaryDirectory(prefix="panelsight-browser-") as directory:
        settings.MEDIA_ROOT = Path(directory) / "media"
        settings.EVIDENCE_ROOT = Path(directory) / "evidence"
        options = webdriver.ChromeOptions()
        for argument in (
            "--headless=new", "--window-size=1440,1000", "--use-fake-device-for-media-stream",
            "--use-fake-ui-for-media-stream", f"--user-data-dir={directory}/profile",
        ):
            options.add_argument(argument)
        driver = webdriver.Chrome(service=Service(executable_path=which("chromedriver")), options=options)
        try:
            yield driver, Path(directory)
        finally:
            driver.quit()


def wait_for(driver, selector):
    return WebDriverWait(driver, 20).until(
        conditions.visibility_of_element_located((By.CSS_SELECTOR, selector))
    )


def login(driver, url, username):
    driver.get(url + "/accounts/login/")
    driver.find_element(By.NAME, "username").send_keys(username)
    driver.find_element(By.NAME, "password").send_keys(PASSWORD)
    driver.find_element(By.CSS_SELECTOR, "button[type=submit]").click()


def test_shared_upload_crop_and_simulated_camera(live_server, accounts, chrome, settings):
    from apps.projects.services import create_device, create_project
    from tests.panel_helpers import publish_reference, workspace_for

    driver, directory = chrome
    settings.REFERENCE_LIVE_ENABLED = True
    settings.INFERENCE_PROVIDER = "abby"
    settings.ABBY_CONFIG = {"base_url": "https://api.abby.abb.com", "api_key": "unit-test-only", "model": "test"}
    project = create_project(accounts["admin"], "Browser smoke project")
    device = create_device(accounts["admin"], project.id, "VMR")
    publish_reference(accounts["admin"], project, device)
    workspace = workspace_for(accounts["inspector"], project)
    file = directory / "panel.png"
    file.write_bytes(encode(pattern(800, 500)))
    login(driver, live_server.url, "admin")
    wait_for(driver, "[data-image-acquisition]")
    assert "/inspection-setup/" in driver.current_url
    driver.find_element(By.CSS_SELECTOR, "[data-file]").send_keys(str(file))
    canvas = wait_for(driver, "[data-canvas]")
    driver.set_window_size(650, 900)
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'})", canvas)
    width, height = driver.execute_script(
        "const r = arguments[0].getBoundingClientRect(); return [r.width, r.height]", canvas
    )
    assert width < 800
    dx, dy = round(width / 4), round(height / 4)
    ActionChains(driver).move_to_element_with_offset(
        canvas, -dx, -dy
    ).click_and_hold().move_by_offset(2 * dx, 2 * dy).release().perform()
    x = int(driver.find_element(By.CSS_SELECTOR, '[data-coordinate="x"]').get_attribute("value"))
    assert abs(x - 200) <= 4
    confirm = wait_for(driver, "[data-confirm-crop]")
    assert confirm.is_enabled()
    confirm.click()
    wait_for(driver, "[data-result]")
    driver.get(live_server.url + "/inspection/")
    wait_for(driver, "form[action*=workspaces]")
    driver.delete_all_cookies()
    login(driver, live_server.url, "inspector")
    driver.get(live_server.url + f"/inspection/workspaces/{workspace.id}/")
    wait_for(driver, "[data-device]")
    driver.find_element(By.CSS_SELECTOR, "[data-device] option[value='" + str(device.id) + "']").click()
    wait_for(driver, "[data-image-acquisition]")
    driver.find_element(By.CSS_SELECTOR, "[data-camera]").click()
    capture = wait_for(driver, "[data-capture]")
    WebDriverWait(driver, 20).until(lambda _: capture.is_enabled())
    driver.execute_script("window.testTrack = document.querySelector('[data-video]').srcObject.getVideoTracks()[0]")
    capture.click()
    wait_for(driver, "[data-retake]")
    assert driver.execute_script("return window.testTrack.readyState") == "ended"
    driver.find_element(By.CSS_SELECTOR, "[data-full]").click()
    driver.find_element(By.CSS_SELECTOR, "[data-confirm-crop]").click()
    wait_for(driver, "[data-result]")
    assert "/inspection/" in driver.current_url
    assert not driver.find_elements(By.CSS_SELECTOR, 'a[href="/inspection-setup/"]')
