class Solution {
    public boolean canAliceWin(int[] nums) {
        int n = nums.length;
        int arr[] = new int[n];
        int dd[] = new int[n];

        int sumarr = 0;
        int sumdd = 0;

        for (int i = 0; i < nums.length; i++) {

            if (nums[i] <= 9) {
                arr[i] = nums[i];
                sumarr += arr[i];
            } else {
                dd[i] = nums[i];
                sumdd += dd[i];
            }
        }

        // Check AFTER the entire loop
        if (sumarr > sumdd || sumarr < sumdd) {
            return true;
        }

        return false;
    }
}
