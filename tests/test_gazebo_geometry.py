"""Static checks only. Requires a real Gazebo engine to validate dynamics."""
import unittest
from xml.etree import ElementTree as ET
from scripts.generate_gazebo_world import generate

class SDFGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root=ET.parse(generate()).getroot()
        cls.robot=cls.root.find('./world/model[@name="cdr01"]')
    def test_links_joints_and_drive(self):
        self.assertEqual(len(self.robot.findall('link')),8)
        self.assertEqual(len(self.robot.findall('joint')),7)
        drive=self.robot.find("plugin[@name='gz::sim::systems::DiffDrive']")
        self.assertEqual(drive.findtext('wheel_radius'),'0.12')
        self.assertEqual(drive.findtext('wheel_separation'),'0.38')
    def test_wheel_inertia_matches_cylinder_axis_and_casters_swivel_and_roll(self):
        wheel = self.robot.find("link[@name='left_wheel']")
        self.assertAlmostEqual(float(wheel.findtext('inertial/inertia/izz')), .0144)
        self.assertAlmostEqual(float(wheel.findtext('inertial/inertia/iyy')), .0078)
        for location in ('front', 'rear'):
            fork = self.robot.find(f"joint[@name='{location}_caster_fork_joint']")
            wheel = self.robot.find(f"joint[@name='{location}_caster_joint']")
            self.assertEqual(fork.findtext('axis/xyz'), '0 0 1')
            self.assertEqual(wheel.findtext('axis/xyz'), '0 1 0')
            self.assertEqual(wheel.findtext('parent'), location+'_caster_fork')

    def test_total_mass_25kg_with_payload(self):
        mass=sum(float(link.findtext('inertial/mass')) for link in self.robot.findall('link'))
        self.assertAlmostEqual(mass,25.0)
    def test_inertias_positive(self):
        for link in self.robot.findall('link'):
            for axis in ('ixx','iyy','izz'):
                self.assertGreater(float(link.findtext('inertial/inertia/'+axis)),0)
    def test_joint_references_and_sensors(self):
        names={link.attrib['name'] for link in self.robot.findall('link')}
        for joint in self.robot.findall('joint'):
            self.assertIn(joint.findtext('parent'),names)
            self.assertIn(joint.findtext('child'),names)
        self.assertIsNotNone(self.robot.find("link[@name='chassis']/sensor[@name='imu']"))

if __name__=='__main__':unittest.main()
